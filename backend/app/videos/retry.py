"""Re-run what failed on a video: preprocess, the first-draft turn, exports and narration clips."""

from uuid import UUID

from app.chats.service import queue_draft_turn
from app.renders.service import queue_render
from app.shared.db import Conn
from app.shared.db.outbox import enqueue_job
from app.videos.schemas import FailedRun

# A run is failed when its latest attempt failed. renders.job_id and voice_clips.job_id point at the
# latest attempt, so an older failed job that was already retried does not count.
FAILED_RUNS_SQL = """array_remove(array[
  case when v.status = 'failed' and not exists (
    select 1 from agent_turns t where t.video_id = v.id and t.kind = 'draft') then 'preprocess' end,
  case when v.status = 'failed' and exists (
    select 1 from agent_turns t where t.video_id = v.id and t.kind = 'draft') then 'draft' end,
  case when exists (
    select 1 from renders r join jobs j on j.id = r.job_id
    where r.video_id = v.id and j.status = 'failed') then 'render' end,
  case when exists (
    select 1 from voice_clips c join jobs j on j.id = c.job_id
    where j.video_id = v.id and j.status = 'failed' and c.status = 'failed') then 'voice' end
], null)"""


async def retry_failed(conn: Conn, video: dict, failed: list[FailedRun]) -> list[FailedRun]:
    """Re-queue each failed run in the caller's transaction. Returns the runs that were queued."""
    video_id: UUID = video["id"]
    workspace_id: UUID = video["workspace_id"]
    queued: list[FailedRun] = []
    if "preprocess" in failed:
        cur = await conn.execute(
            "update videos set status = 'uploaded'"
            " where id = %s and status = 'failed' and raw_uri is not null",
            (video_id,),
        )
        if cur.rowcount:
            await enqueue_job(
                conn,
                workspace_id=workspace_id,
                video_id=video_id,
                kind="preprocess",
                subject_id=video_id,
                cancellable=False,
            )
            queued.append("preprocess")
    if "draft" in failed:
        cur = await conn.execute(
            "update videos set status = 'drafting' where id = %s and status = 'failed'", (video_id,)
        )
        chat = await (
            await conn.execute(
                "select chat_id from agent_turns where video_id = %s and kind = 'draft'"
                " order by created_at desc limit 1",
                (video_id,),
            )
        ).fetchone()
        if cur.rowcount and chat is not None:
            await queue_draft_turn(conn, workspace_id, video_id, chat["chat_id"])
            queued.append("draft")
    if "render" in failed:
        rows = await (
            await conn.execute(
                """select r.version_id, r.preset from renders r join jobs j on j.id = r.job_id
                   where r.video_id = %s and j.status = 'failed'""",
                (video_id,),
            )
        ).fetchall()
        for row in rows:
            await queue_render(conn, video_id=video_id, version_id=row["version_id"], preset=row["preset"])
        if rows:
            queued.append("render")
    if "voice" in failed:
        rows = await (
            await conn.execute(
                """select c.id, c.job_id from voice_clips c join jobs j on j.id = c.job_id
                   where j.video_id = %s and j.status = 'failed' and c.status = 'failed'
                   for update of c""",
                (video_id,),
            )
        ).fetchall()
        clips: dict[UUID, list[UUID]] = {}
        for row in rows:
            clips.setdefault(row["job_id"], []).append(row["id"])
        for ids in clips.values():
            job_id = await enqueue_job(
                conn, workspace_id=workspace_id, video_id=video_id, kind="voice", subject_id=video_id
            )
            await conn.execute(
                "update voice_clips set status = 'pending', error = null, job_id = %s where id = any(%s)",
                (job_id, ids),
            )
        if clips:
            queued.append("voice")
    return queued
