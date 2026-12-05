"""Single-flight renders of immutable saved versions."""

from uuid import UUID, uuid4

from app.contracts.editdoc import EditDoc
from app.renders.schemas import RenderPreset, RenderQueued
from app.shared.db import Conn
from app.shared.db.outbox import enqueue_job
from app.shared.errors import not_found
from app.shared.job_state import as_job
from app.voice.service import queue_narration

FORMATS: dict[RenderPreset, tuple[str, str]] = {
    "mp4_1080": ("mp4", "video/mp4"),
    "mp4_720": ("mp4", "video/mp4"),
    "gif": ("gif", "image/gif"),
    "srt": ("srt", "application/x-subrip"),
}


async def queue_render(conn: Conn, *, video_id: UUID, version_id: UUID, preset: RenderPreset) -> RenderQueued:
    cur = await conn.execute(
        "select workspace_id, doc from edit_versions where id = %s and video_id = %s",
        (version_id, video_id),
    )
    version = await cur.fetchone()
    if version is None:
        raise not_found("saved version")
    # The caller's transaction owns the per-version/preset lock through both writes.
    await conn.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"render:{version_id}:{preset}",)
    )
    cur = await conn.execute(
        """select j.*, r.id as render_id from renders r join jobs j on j.id = r.job_id
           where r.video_id = %s and r.version_id = %s and r.preset = %s""",
        (video_id, version_id, preset),
    )
    previous = await cur.fetchone()
    if previous is not None and previous["status"] not in ("failed", "cancelled"):
        return RenderQueued(render_id=str(previous["render_id"]), job=as_job(previous))

    workspace_id = version["workspace_id"]
    render_id = previous["render_id"] if previous else uuid4()
    doc = EditDoc.model_validate(version["doc"])
    await queue_narration(conn, workspace_id=workspace_id, video_id=video_id, doc=doc)
    job_id = await enqueue_job(
        conn, workspace_id=workspace_id, video_id=video_id, kind="render", subject_id=render_id
    )
    await conn.execute(
        """insert into renders (id, workspace_id, video_id, version_id, preset, job_id)
           values (%s, %s, %s, %s, %s, %s)
           on conflict (version_id, preset) do update set job_id = excluded.job_id, uri = null""",
        (render_id, workspace_id, video_id, version_id, preset, job_id),
    )
    cur = await conn.execute("select * from jobs where id = %s", (job_id,))
    job = await cur.fetchone()
    assert job is not None
    return RenderQueued(render_id=str(render_id), job=as_job(job))
