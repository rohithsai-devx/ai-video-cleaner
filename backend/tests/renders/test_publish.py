"""Verify durable publishing with an actual encoder and stored output bytes."""

import asyncio
import io
import json
import math
import os
import struct
import wave
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr

from app.contracts.editdoc import EditDoc
from app.edits.service import create_initial_draft
from app.pipeline.worker import _dispatch
from app.providers import build
from app.renders import worker as renders
from app.shared import db
from app.shared.audio import measure_loudness
from app.shared.config import get_settings
from app.shared.db.job_relay import Delivery
from app.shared.ffmpeg import _ffmpeg, probe
from app.shared.storage import get_storage
from app.voice import worker as voice
from tests.factories import _user

pytestmark = pytest.mark.skipif(
    os.getenv("STEPWISE_PUBLISH_SMOKE") != "1", reason="needs local GCS and FFmpeg with libass"
)


async def test_voice_render_all_presets_and_cleaned_share(
    client: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = get_settings()
    assert s.database_url_worker and s.database_url_relay and s.storage_emulator_host
    speech = io.BytesIO()
    with wave.open(speech, "wb") as audio:
        audio.setparams((1, 2, 24_000, 0, "NONE", "not compressed"))
        samples = [round(2000 * math.sin(2 * math.pi * i / 24)) for i in range(21_600)]
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    speech_path = tmp_path / "narration.wav"
    speech_path.write_bytes(speech.getvalue())
    spoken = []

    def provider_fixture(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/audio/speech")
        spoken.append(json.loads(req.content)["input"])
        return httpx.Response(200, content=speech.getvalue())

    providers = build(
        s.model_copy(update={"openai_api_key": SecretStr("speech-fixture")}),
        transport=httpx.MockTransport(provider_fixture),
    )
    monkeypatch.setattr(voice, "_providers", lambda: providers)
    storage = get_storage()
    headers, stranger = await _user(client), await _user(client)
    workspace = UUID((await client.get("/me", headers=headers)).json()["workspaces"][0]["id"])
    res = await client.post("/videos", headers=headers, json={"title": "Publish fixture"})
    assert res.status_code == 201, res.text
    video = UUID(res.json()["video_id"])
    path = f"/videos/{video}"

    source = tmp_path / "source.mp4"
    await _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=320x180:r=30",
        "-t",
        "3.0",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(source),
    )
    mezz, raw, context = storage.mezz_uri(video), storage.raw_uri(video), storage.context_uri(video)
    await storage.upload_file(mezz, source, "video/mp4")
    await storage.upload_file(raw, source, "video/mp4")
    await storage.put(
        context,
        b'{"clicks":[{"t":0.4,"x":0.5,"y":0.5,"source":"extension"}]}',
        "application/json",
    )

    doc = EditDoc.model_validate(
        {
            "clips": [
                {"id": "c1", "src": [1, 2], "speed": 2, "freeze_s": 0.2},
                {"id": "c2", "src": [0, 1]},
            ],
            "voice": {"mode": "ai", "voice_id": "coral"},
            "lines": [
                {"id": "l1", "clip_id": "c1", "offset": 0, "text": "Fixture line."},
                {"id": "l2", "clip_id": "c2", "offset": 0, "text": "Fixture line."},
            ],
            "effects": {
                "crop": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8},
                "zooms": [{"id": "z1", "src": [0, 1], "x": 0.5, "y": 0.5, "scale": 1.5}],
                "blurs": [{"id": "b1", "src": [0.1, 0.9], "rect": {"x": 0.3, "y": 0.3, "w": 0.2, "h": 0.2}}],
                "cursor": {"highlight": True},
                "background": {"enabled": True, "padding": 0.07, "radius": 18},
                "title_cards": [{"id": "t1", "at": "start", "text": "Release {notes}", "dur": 0.5}],
            },
        }
    )

    await db.open_worker_pool(s.database_url_worker)
    try:
        async with db.worker_tx(workspace) as conn:
            await conn.execute(
                """update videos set status = 'ready', raw_uri = %s, mezz_uri = %s, context_uri = %s,
                   duration_s = 3, width = 320, height = 180 where id = %s""",
                (raw, mezz, context, video),
            )
            version = await create_initial_draft(conn, workspace, video, doc)

        share_body = {"kind": "cleaned", "version_id": str(version)}
        first, repeated = await asyncio.gather(
            client.post(f"{path}/shares", headers=headers, json=share_body),
            client.post(f"{path}/shares", headers=headers, json=share_body),
        )
        assert {first.status_code, repeated.status_code} == {200, 201}, (first.text, repeated.text)
        assert first.json()["slug"] == repeated.json()["slug"]
        public_path = f"/s/{first.json()['slug']}"
        pending = await client.get(public_path)
        assert pending.status_code == 409
        assert pending.json()["code"] == "cleaned_not_available"
        assert pending.json()["status"] == "pending"
        assert (await client.get("/s/unknown_link")).status_code == 404

        async with await db.connect_as(s.database_url_relay, db.RELAY_ROLE) as relay:
            rows = await (
                await relay.execute(
                    "select id, payload from outbox where video_id = %s and queue = 'voice'", (video,)
                )
            ).fetchall()
        assert len(rows) == 1
        voice_job = UUID(rows[0]["payload"]["job_id"])
        await _dispatch(
            Delivery(rows[0]["id"], workspace, video, "voice", voice_job), voice.process_voice, storage
        )
        assert spoken == ["Fixture line."]
        draft = (await client.get(f"{path}/draft", headers=headers)).json()
        assert draft["media"]["voice"] == {"lines_ready": 2, "lines_pending": 0, "lines_failed": 0}
        assert draft["playback"]["duration"] == 2.4
        assert draft["playback"]["units"][0]["hold_s"] == 0.2
        line_gain = draft["playback"]["lines"][0]["gain"]
        assert line_gain > 1
        async with httpx.AsyncClient() as gcs:
            wav = await gcs.get(draft["doc"]["lines"][0]["audio"]["url"])
            assert wav.is_success and wav.content == speech.getvalue()

        for preset, ext in [("mp4_1080", "mp4"), ("mp4_720", "mp4"), ("gif", "gif"), ("srt", "srt")]:
            body = {"version_id": str(version), "preset": preset}
            a, b = await asyncio.gather(
                client.post(f"{path}/renders", headers=headers, json=body),
                client.post(f"{path}/renders", headers=headers, json=body),
            )
            assert a.status_code == b.status_code == 202 and a.json() == b.json(), (a.text, b.text)
            render_id, job = a.json()["render_id"], a.json()["job"]
            jid = UUID(job["id"])
            render_path = f"/renders/{render_id}"
            assert (await client.get(render_path, headers=stranger)).status_code == 404
            assert (await client.post(f"/jobs/{jid}/cancel", headers=stranger)).status_code == 404
            await _dispatch(Delivery(0, workspace, video, "render", jid), renders.process_render, storage)
            done = await client.get(render_path, headers=headers)
            assert done.json()["job"]["status"] == "done", done.text
            assert done.json()["job"]["pct"] == 100
            async with httpx.AsyncClient() as gcs:
                downloaded = await gcs.get(done.json()["url"])
            assert downloaded.is_success and downloaded.content
            exported = tmp_path / f"{preset}.{ext}"
            exported.write_bytes(downloaded.content)
            if ext == "srt":
                assert exported.read_text().count("Fixture line.") == 2
                assert "00:00:00,500 --> 00:00:01,400" in exported.read_text()
            else:
                info = await probe(exported)
                assert (info.width, info.height) == (256, 144)
                assert info.has_audio is (ext == "mp4")
                assert info.duration == pytest.approx(2.4, abs=0.12)
                if info.has_audio:
                    source_level = await measure_loudness(speech_path)
                    assert source_level is not None
                    assert await measure_loudness(exported) == pytest.approx(
                        source_level + 20 * math.log10(line_gain), abs=1.5
                    )
            refused = await client.post(f"/jobs/{jid}/cancel", headers=headers)
            assert refused.status_code == 409
            assert refused.json()["code"] == "not_cancellable" and refused.json()["status"] == "done"

        public = await client.get(public_path)
        assert public.status_code == 200 and public.json()["title"] == "Publish fixture"
        async with httpx.AsyncClient() as gcs:
            response = await gcs.get(public.json()["playback_url"])
            assert response.content == (tmp_path / "mp4_1080.mp4").read_bytes()

        saved = await client.post(f"{path}/versions", headers=headers, json={"base_rev": 1, "name": "Second"})
        assert saved.status_code == 201, saved.text
        second_version = saved.json()["id"]
        other_share = await client.post(
            f"{path}/shares",
            headers=headers,
            json={"kind": "cleaned", "version_id": second_version},
        )
        assert other_share.status_code == 201 and other_share.json()["slug"] != first.json()["slug"]
        links = await client.get(f"{path}/shares", headers=headers)
        assert {link["version_id"] for link in links.json()} == {str(version), second_version}

        render_body = {"version_id": second_version, "preset": "mp4_1080"}
        queued = (await client.post(f"{path}/renders", headers=headers, json=render_body)).json()
        jid = UUID(queued["job"]["id"])
        entered, exited = asyncio.Event(), asyncio.Event()

        async def stalled_encode(*_args: object) -> bool:
            entered.set()
            try:
                await asyncio.Future[None]()
            finally:
                exited.set()
            return True

        monkeypatch.setattr(renders, "encode_video", stalled_encode)
        work = asyncio.create_task(
            _dispatch(Delivery(0, workspace, video, "render", jid), renders.process_render, storage)
        )
        try:
            async with asyncio.timeout(10):
                await entered.wait()
                cancelled = await client.post(f"/jobs/{jid}/cancel", headers=headers)
                assert cancelled.status_code == 202 and cancelled.json()["status"] == "cancelled"
                await work
                assert exited.is_set()
        finally:
            if not work.done():
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
        assert not await storage.exists(storage.render_uri(video, jid, "mp4"))
        repeated_cancel = await client.post(f"/jobs/{jid}/cancel", headers=headers)
        assert repeated_cancel.json() == cancelled.json()
        retry = (await client.post(f"{path}/renders", headers=headers, json=render_body)).json()
        assert retry["render_id"] == queued["render_id"]
        assert retry["job"]["id"] != str(jid) and retry["job"]["status"] == "queued"

        # A corrupt storage object must fail durably before making the public link playable.
        monkeypatch.undo()
        await storage.put(mezz, b"not video content", "video/mp4")
        retry_id = UUID(retry["job"]["id"])
        await _dispatch(
            Delivery(0, workspace, video, "render", retry_id),
            renders.process_render,
            storage,
        )
        failed = await client.get(f"/jobs/{retry_id}", headers=headers)
        assert failed.json()["status"] == "failed" and failed.json()["error"]["code"] == "encoder_failed"
        failed_render = await client.get(f"/renders/{retry['render_id']}", headers=headers)
        assert failed_render.json()["url"] is None
        failed_share = await client.get(f"/s/{other_share.json()['slug']}")
        assert failed_share.status_code == 409
        assert failed_share.json()["code"] == "cleaned_not_available"
        assert failed_share.json()["status"] == "failed"
    finally:
        await db.close_worker_pool()
