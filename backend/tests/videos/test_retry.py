"""Library Retry re-queues the failed run on the same video and leaves nothing else behind."""

from typing import Any
from uuid import UUID, uuid4

import httpx
from psycopg.rows import dict_row

from app.contracts.editdoc import Clip, EditDoc, VoiceSettings
from app.edits.service import create_initial_draft

# ruff: noqa: F401, F811
from tests.factories import FakeStorage, _uploaded_video, _user, api, published, storage, worker_tx


async def _jobs(workspace: str, video: str, kind: str) -> list[dict[str, Any]]:
    async with worker_tx(workspace) as conn:
        conn.row_factory = dict_row
        cur = await conn.execute(
            "select id, status from jobs where video_id = %s and kind = %s order by created_at", (video, kind)
        )
        return await cur.fetchall()


async def test_retry_preprocess_and_draft(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    video = await _uploaded_video(api, h, storage)
    vid, workspace = video["id"], video["workspace_id"]
    assert video["failed_runs"] == []
    assert (await api.post(f"/videos/{vid}/retry", headers=h)).status_code == 409

    [first] = await _jobs(workspace, vid, "preprocess")
    async with worker_tx(workspace) as conn:
        await conn.execute("update jobs set status = 'failed' where id = %s", (first["id"],))
        await conn.execute("update videos set status = 'failed', error = 'x' where id = %s", (vid,))
    listed = (await api.get("/videos", headers=h)).json()["items"]
    assert [v["failed_runs"] for v in listed if v["id"] == vid] == [["preprocess"]]

    r = await api.post(f"/videos/{vid}/retry", headers=h)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "uploaded" and r.json()["failed_runs"] == []
    jobs = await _jobs(workspace, vid, "preprocess")
    assert [j["status"] for j in jobs] == ["failed", "queued"]
    assert len((await api.get("/videos", headers=h)).json()["items"]) == 1  # no second video

    # Preprocess finished, then the first-draft turn failed.
    async with worker_tx(workspace) as conn:
        conn.row_factory = dict_row
        chat = await (
            await conn.execute(
                "insert into chats (workspace_id, video_id, title) values (%s, %s, 'Demo') returning id",
                (workspace, vid),
            )
        ).fetchone()
        assert chat is not None
        await conn.execute(
            "insert into agent_turns (workspace_id, video_id, chat_id, status, kind)"
            " values (%s, %s, %s, 'failed', 'draft')",
            (workspace, vid, chat["id"]),
        )
        await conn.execute("update videos set status = 'failed' where id = %s", (vid,))
    assert (await api.get(f"/videos/{vid}", headers=h)).json()["failed_runs"] == ["draft"]
    r = await api.post(f"/videos/{vid}/retry", headers=h)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "drafting" and r.json()["failed_runs"] == []
    async with worker_tx(workspace) as conn:
        conn.row_factory = dict_row
        turns = await (
            await conn.execute(
                "select chat_id, status from agent_turns where video_id = %s order by created_at", (vid,)
            )
        ).fetchall()
    assert [(t["chat_id"], t["status"]) for t in turns] == [(chat["id"], "failed"), (chat["id"], "queued")]
    events = (await api.get(f"/chats/{chat['id']}/events", headers=h)).json()
    assert [e["type"] for e in events] == ["user"]


async def test_retry_export_and_voice(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    video = await _uploaded_video(api, h, storage)
    vid, workspace = video["id"], video["workspace_id"]
    render_job, voice_job, clip_job = uuid4(), uuid4(), uuid4()
    async with worker_tx(workspace) as conn:
        conn.row_factory = dict_row
        await conn.execute("update videos set status = 'ready' where id = %s", (vid,))
        doc = EditDoc(clips=[Clip(id="c1", src=(0, 8))], voice=VoiceSettings(mode="original"))
        version = await create_initial_draft(conn, UUID(workspace), UUID(vid), doc)
        for job, kind in ((render_job, "render"), (voice_job, "voice")):
            await conn.execute(
                "insert into jobs (id, workspace_id, video_id, kind, subject_id, status)"
                " values (%s, %s, %s, %s, %s, 'failed')",
                (job, workspace, vid, kind, vid),
            )
        await conn.execute(
            "insert into renders (workspace_id, video_id, version_id, preset, job_id)"
            " values (%s, %s, %s, 'mp4_1080', %s)",
            (workspace, vid, version, render_job),
        )
        await conn.execute(
            "insert into voice_clips (workspace_id, key, status, text, voice_id, job_id)"
            " values (%s, %s, 'failed', 'Hello', 'alloy', %s)",
            (workspace, f"k-{clip_job}", voice_job),
        )
    before = (await api.get(f"/videos/{vid}", headers=h)).json()
    assert before["status"] == "ready" and before["failed_runs"] == ["render", "voice"]

    r = await api.post(f"/videos/{vid}/retry", headers=h)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "ready" and r.json()["failed_runs"] == []
    assert [j["status"] for j in await _jobs(workspace, vid, "render")] == ["failed", "queued"]
    assert [j["status"] for j in await _jobs(workspace, vid, "voice")] == ["failed", "queued"]
    async with worker_tx(workspace) as conn:
        conn.row_factory = dict_row
        clip = await (
            await conn.execute("select status, job_id from voice_clips where key = %s", (f"k-{clip_job}",))
        ).fetchone()
    assert clip is not None and clip["status"] == "pending" and clip["job_id"] != voice_job
    assert (await api.post(f"/videos/{vid}/retry", headers=h)).status_code == 409
