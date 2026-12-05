import asyncio
from json import dumps
from uuid import UUID

import httpx
from psycopg.rows import dict_row

from app.contracts.editdoc import Clip, EditDoc, VoiceSettings
from app.edits.service import create_initial_draft

# ruff: noqa: F401, F811
from tests.factories import FakeStorage, _user, api, published, storage, worker_tx


async def _seed_video(
    api: httpx.AsyncClient, storage: FakeStorage, headers: dict[str, str]
) -> tuple[str, str, str]:
    workspace = (await api.get("/me", headers=headers)).json()["workspaces"][0]["id"]
    created = await api.post("/videos", headers=headers, json={})
    assert created.status_code == 201, created.text
    video = created.json()["video_id"]
    mezz = storage.mezz_uri(video)
    context = f"gs://{storage.bucket_name}/context/{video}/index.json"
    storage.objects.add(mezz)
    storage.blobs[context] = dumps(
        {
            "words": [{"w": "Original", "start": 2, "end": 2.5}],
            "utterances": [{"start": 2, "end": 2.5, "text": "Original"}],
            "clicks": [{"t": 3, "x": 0.25, "y": 0.5, "source": "extension", "kind": "click"}],
        }
    ).encode()
    async with worker_tx(workspace) as conn:
        conn.row_factory = dict_row
        await conn.execute(
            """update videos set status = 'ready', raw_uri = %s, mezz_uri = %s, context_uri = %s,
               duration_s = 8, width = 1920, height = 1080 where id = %s""",
            (storage.raw_uri(video), mezz, context, video),
        )
        seed = EditDoc(clips=[Clip(id="c1", src=(0, 8))], voice=VoiceSettings(mode="original"))
        v1 = str(await create_initial_draft(conn, UUID(workspace), UUID(video), seed))
        assert str(await create_initial_draft(conn, UUID(workspace), UUID(video), seed)) == v1
    return workspace, video, v1


async def test_draft_history_versions_and_conflicts(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    headers = await _user(api)
    stranger = await _user(api)
    workspace, video, v1 = await _seed_video(api, storage, headers)
    url = f"/videos/{video}/draft"
    versions = f"/videos/{video}/versions"
    assert (await api.get(url, headers=stranger)).status_code == 404
    assert (await api.get(f"/versions/{v1}", headers=stranger)).status_code == 404
    original = (await api.get(url, headers=headers)).json()
    assert original["base_version_id"] == v1 and original["playback"]["duration"] == 8
    assert original["rev"] == 1 and not original["dirty"]

    ops = [
        {"op": "clip.split", "clip_id": "c1", "at": 3, "temp_id": "tmp_right"},
        {"op": "clip.rename", "clip_id": "tmp_right", "label": "Outro"},
    ]
    dry_run = await api.patch(url, headers=headers, json={"base_rev": 1, "ops": ops, "dry_run": True})
    assert dry_run.status_code == 200, dry_run.text
    assert dry_run.json()["created"] == [{"temp_id": "tmp_right", "id": "new:0"}]
    assert (await api.get(url, headers=headers)).json() == original
    rejected = await api.patch(
        url,
        headers=headers,
        json={
            "base_rev": 1,
            "ops": [
                *ops,
                {"op": "clip.trim", "clip_id": "tmp_right", "start": 2},
            ],
        },
    )
    assert rejected.status_code == 422 and rejected.json()["index"] == 2
    assert (await api.get(url, headers=headers)).json() == original

    edit = await api.patch(url, headers=headers, json={"base_rev": 1, "ops": ops})
    assert edit.status_code == 200, edit.text
    assert edit.json()["rev"] == 2
    right = edit.json()["created"][0]["id"]
    assert right != "new:0" and edit.json()["doc"]["clips"][1]["label"] == "Outro"
    stale = await api.patch(url, headers=headers, json={"base_rev": 1, "ops": ops})
    assert stale.status_code == 409, stale.text
    assert stale.json()["rev"] == 2 and stale.json()["draft"]["rev"] == 2
    assert {item["id"] for item in stale.json()["conflicts"]} == {"c1", "clip_order"}

    racers = await asyncio.gather(
        *(
            api.patch(
                url,
                headers=headers,
                json={"base_rev": 2, "ops": [{"op": "clip.rename", "clip_id": right, "label": label}]},
            )
            for label in ("First", "Second")
        )
    )
    assert sorted(result.status_code for result in racers) == [200, 409]
    first_undo = await api.post(f"{url}/undo", headers=headers, json={"base_rev": 3})
    assert first_undo.status_code == 200, first_undo.text
    assert first_undo.json()["doc"]["clips"][1]["label"] == "Outro"
    second_undo = await api.post(f"{url}/undo", headers=headers, json={"base_rev": 4})
    assert second_undo.json()["doc"] == original["doc"] and second_undo.json()["can_redo"]
    redo = await api.post(f"{url}/redo", headers=headers, json={"base_rev": 5})
    assert redo.json()["doc"] == first_undo.json()["doc"] and redo.json()["can_redo"]
    branched = await api.patch(
        url,
        headers=headers,
        json={
            "base_rev": 6,
            "ops": [
                {"op": "clip.rename", "clip_id": right, "label": "Branch"},
            ],
        },
    )
    assert branched.status_code == 200 and branched.json()["rev"] == 7
    assert not (await api.get(url, headers=headers)).json()["can_redo"]

    rejected_checkout = await api.post(f"{url}/checkout", headers=headers, json={"version_id": v1})
    assert rejected_checkout.status_code == 409 and rejected_checkout.json()["code"] == "unsaved_changes"
    saved = await api.post(versions, headers=headers, json={"base_rev": 7, "name": "Branch"})
    assert saved.status_code == 201 and saved.json()["n"] == 2
    v2 = saved.json()["id"]
    checked = await api.post(f"{url}/checkout", headers=headers, json={"version_id": v1})
    assert checked.json()["rev"] == 8 and checked.json()["doc"] == original["doc"]
    restored = await api.post(versions, headers=headers, json={"base_rev": 8, "name": "Restore"})
    assert restored.status_code == 201 and restored.json()["n"] == 3
    listed = (await api.get(versions, headers=headers)).json()
    assert [(item["n"], item["parent_id"]) for item in listed] == [(1, None), (2, v1), (3, v1)]
    assert listed[1]["summary"]["clips_added"] == 1
    assert (await api.get(f"/versions/{v2}", headers=headers)).json()["doc"]["clips"][1]["label"] == "Branch"

    async with worker_tx(workspace) as conn:
        cur = await conn.execute("select rev, dirty from edit_drafts where video_id = %s", (video,))
        assert await cur.fetchone() == (8, False)
        cur = await conn.execute("select rev from edit_draft_revs where video_id = %s order by rev", (video,))
        assert await cur.fetchall() == [(rev,) for rev in range(1, 9)]


async def test_draft_playback_reads_media_and_queues_voice_once(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    headers = await _user(api)
    workspace, video, _ = await _seed_video(api, storage, headers)
    url = f"/videos/{video}/draft"
    original = await api.get(url, headers=headers)
    assert original.status_code == 200, original.text
    assert original.json()["playback"]["captions"] == [{"text": "Original", "out_start": 2, "out_end": 2.5}]
    assert original.json()["playback"]["effects"]["clicks"][0]["out_t"] == 3
    ops = [
        {"op": "voice.set", "mode": "ai"},
        {"op": "line.add", "clip_id": "c1", "offset": 7.8, "text": "This line takes more than a moment."},
    ]
    dry_run = await api.patch(url, headers=headers, json={"base_rev": 1, "ops": ops, "dry_run": True})
    assert dry_run.status_code == 200, dry_run.text
    async with worker_tx(workspace) as conn:
        cur = await conn.execute("select count(*) from jobs where video_id = %s", (video,))
        assert await cur.fetchone() == (0,)
    applied = await api.patch(url, headers=headers, json={"base_rev": 1, "ops": ops})
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["playback"]["units"][0]["hold_s"] > 0
    assert {issue["rule"] for issue in body["issues"]["introduced"]} == {"line_overrun", "audio_pending"}
    line = body["doc"]["lines"][0]
    duplicate = await api.patch(
        url,
        headers=headers,
        json={
            "base_rev": 2,
            "ops": [
                {"op": "line.set", "line_id": line["id"], "text": line["text"]},
            ],
        },
    )
    assert duplicate.status_code == 200, duplicate.text
    audio_uri = f"gs://{storage.bucket_name}/voice/{video}.mp3"
    storage.objects.add(audio_uri)
    async with worker_tx(workspace) as conn:
        cur = await conn.execute("select count(*) from jobs where video_id = %s and kind = 'voice'", (video,))
        assert await cur.fetchone() == (1,)
        await conn.execute("update voice_clips set status = 'ready', dur = 2.5, uri = %s", (audio_uri,))

    ready = (await api.get(url, headers=headers)).json()
    assert ready["doc"]["lines"][0]["audio"] == {
        "status": "ready",
        "dur": 2.5,
        "url": f"http://fake-play/voice/{video}.mp3",
    }
    assert ready["playback"]["duration"] == 10.3 and ready["media"]["voice"]["lines_ready"] == 1
