"""Opt-in acceptance check with Postgres, Redis, fake-GCS and the repository's sample media."""

import asyncio
import json
import os
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import cast
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr
from sse_starlette.event import ServerSentEvent

from app.providers import build
from app.shared import db
from app.shared.config import get_settings
from app.shared.db.job_relay import Delivery
from app.shared.storage import get_storage
from app.videos.router import video_events
from tests.factories import _user

pytestmark = pytest.mark.skipif(
    os.getenv("STEPWISE_UPLOAD_SMOKE") != "1", reason="needs local GCS and ffmpeg"
)


async def test_real_upload_reaches_persisted_first_draft(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.pipeline import upload
    from app.pipeline.worker import _dispatch

    settings = get_settings().model_copy(
        update={
            "openai_api_key": SecretStr("recorded-fixture"),
            "transcribe_provider": "openai",
            "gemma_base_url": "https://fixture.invalid/v1",
        }
    )
    assert settings.storage_emulator_host and settings.database_url_worker and settings.database_url_relay
    used = set[str]()

    def provider_fixture(request: httpx.Request) -> httpx.Response:
        used.add(request.url.path)
        if request.url.path.endswith("/audio/transcriptions"):
            assert b'filename="audio.mp3"' in request.content
            return httpx.Response(200, json={"words": [{"word": "Welcome.", "start": 0.2, "end": 0.9}]})
        assert request.url.host == "fixture.invalid" and request.url.path.endswith("/chat/completions")
        content = json.loads(request.content)["messages"][1]["content"]
        assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        frames = json.loads(content[0]["text"])["hints"]["frames"]
        click = next((f for f in frames if f["pointer_hint"] is not None), None)
        clicks = (
            []
            if click is None
            else [
                {
                    "frame": click["id"],
                    "x": click["pointer_hint"][0],
                    "y": click["pointer_hint"][1],
                    "confidence": 0.9,
                }
            ]
        )
        description = {
            "label": "Sample screen",
            "actions": [],
            "headings": [],
            "screen_text": [],
            "clicks": clicks,
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(description)}}]})

    monkeypatch.setattr(upload, "get_settings", lambda: settings)
    monkeypatch.setattr(
        upload,
        "build",
        lambda settings, **kwargs: build(
            settings,
            transport=httpx.MockTransport(provider_fixture),
            **kwargs,
        ),
    )
    storage = get_storage()
    assert storage.emulator_url
    headers = await _user(client)
    me = (await client.get("/me", headers=headers)).json()
    user_id, workspace_id = UUID(me["user"]["id"]), UUID(me["workspaces"][0]["id"])
    result = await client.post("/videos", headers=headers, json={"title": "Sample upload"})
    assert result.status_code == 201, result.text
    create = result.json()
    video_id = UUID(create["video_id"])
    path = f"/videos/{video_id}"
    sample = Path(__file__).parents[1] / "fixtures" / "recording.mp4"
    data = await asyncio.to_thread(sample.read_bytes)
    async with httpx.AsyncClient() as gcs:
        put = await gcs.put(
            create["upload_url"],
            content=data,
            headers={
                "Content-Range": f"bytes 0-{len(data) - 1}/{len(data)}",
            },
        )
        assert put.is_success, put.text
    initial = await client.post(f"{path}/uploaded", headers=headers)
    assert initial.status_code == 202 and initial.json()["status"] == "uploaded", initial.text

    async with await db.connect_as(settings.database_url_relay, db.RELAY_ROLE) as relay:
        rows = await (
            await relay.execute(
                "select id, payload from outbox where video_id = %s and queue = 'preprocess'",
                (video_id,),
            )
        ).fetchall()
    assert len(rows) == 1
    job_id = UUID(rows[0]["payload"]["job_id"])
    delivery = Delivery(rows[0]["id"], workspace_id, video_id, "preprocess", job_id)

    response = await video_events(video_id, user_id)
    stream = cast(AsyncGenerator[ServerSentEvent, None], response.body_iterator)
    await db.open_worker_pool(settings.database_url_worker)
    try:
        async with asyncio.timeout(120):
            first = await anext(stream)
            assert isinstance(first.data, str) and json.loads(first.data)["data"]["status"] == "uploaded"
            await _dispatch(delivery, upload.process_upload, storage)

            async def _quiet_turn(*_args: object, **_kwargs: object) -> tuple[str, int]:
                return "Draft is ready.", 0

            monkeypatch.setattr("app.agent.run.run_model", _quiet_turn)
            async with await db.connect_as(settings.database_url_relay, db.RELAY_ROLE) as relay:
                agent_rows = await (
                    await relay.execute(
                        "select payload from outbox where video_id = %s and queue = 'agent'",
                        (video_id,),
                    )
                ).fetchall()
            assert len(agent_rows) == 1
            from app.agent.run import process_turn

            await process_turn(workspace_id, video_id, UUID(agent_rows[0]["payload"]["job_id"]), storage)
            statuses = []
            while "ready" not in statuses:
                event = await anext(stream)
                if event.event == "video.status":
                    assert isinstance(event.data, str)
                    statuses.append(json.loads(event.data)["data"]["status"])
        assert statuses == ["processing", "drafting", "ready"]
        async with db.worker_tx(workspace_id) as conn:
            video = await (await conn.execute("select * from videos where id = %s", (video_id,))).fetchone()
            assert video and video["status"] == "ready"
            variants = await (
                await conn.execute(
                    "select d.rev, d.doc, e.n from edit_drafts d"
                    " join edit_versions e on e.id = d.base_version_id where d.video_id = %s",
                    (video_id,),
                )
            ).fetchall()
        assert len(variants) == 1 and variants[0]["rev"] == variants[0]["n"] == 1
        assert variants[0]["doc"]["voice"]["mode"] == "original" and variants[0]["doc"]["clips"]
        video_api = await client.get(path, headers=headers)
        assert video_api.json()["head_version_n"] == 1
        job_api = await client.get(f"/jobs/{job_id}", headers=headers)
        assert job_api.status_code == 200, job_api.text
        assert job_api.json()["status"] == "done" and job_api.json()["pct"] == 100
        assert (await client.post(f"{path}/uploaded", headers=headers)).json()["status"] == "ready"
        context = json.loads(await asyncio.to_thread(storage.download_bytes, video["context_uri"]))
        assert context["words"][0]["w"] == "Welcome."
        assert context["timeline"][0]["speech"] == "Welcome."
        assert any(scene["label"] == "Sample screen" for scene in context["scenes"].values())
        assert any(click["source"] == "vision" for click in context["clicks"])
        assert await asyncio.to_thread(storage.download_bytes, video["raw_uri"]) == data
        assert (await asyncio.to_thread(storage.download_bytes, video["mezz_uri"]))[4:8] == b"ftyp"
        assert (await asyncio.to_thread(storage.download_bytes, video["poster_uri"]))[:2] == b"\xff\xd8"
        assert await storage.exists(video["audio_uri"]) and await storage.exists(video["peaks_uri"])
        assert any(path.endswith("/audio/transcriptions") for path in used)
        assert any(path.endswith("/chat/completions") for path in used)
    finally:
        await stream.aclose()
        await db.close_worker_pool()
        await client.delete(path, headers=headers)
