"""Durable job transitions and their post-commit progress events."""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from app.contracts.jobs import Job, JobError, JobErrorCode
from app.shared.db import worker_tx
from app.shared.events import publish


class JobFailure(Exception):
    def __init__(self, code: JobErrorCode, message: str):
        super().__init__(message)
        self.error = JobError(code=code, message=message)


def as_job(row: dict[str, Any]) -> Job:
    return Job.model_validate({**row, "id": str(row["id"]), "subject_id": str(row["subject_id"])})


async def job_active(workspace_id: UUID, job_id: UUID) -> bool:
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute("select status from jobs where id = %s", (job_id,))
        row = await cur.fetchone()
    return row is not None and row["status"] == "running"


async def start_job(workspace_id: UUID, video_id: UUID, job_id: UUID) -> bool:
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute(
            "update jobs set status = 'running', started_at = coalesce(started_at, now())"
            " where id = %s and video_id = %s and status in ('queued', 'running') returning *",
            (job_id, video_id),
        )
        row = await cur.fetchone()
    if not row:
        return False
    await publish(video_id, "job.updated", as_job(row))
    return True


async def update_job(
    workspace_id: UUID,
    video_id: UUID,
    job_id: UUID,
    *,
    pct: int,
    cancellable: bool | None = None,
) -> bool:
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute(
            "update jobs set pct = greatest(pct, %s), cancellable = cancellable and coalesce(%s, true)"
            " where id = %s and video_id = %s and status = 'running' returning *",
            (pct, cancellable, job_id, video_id),
        )
        row = await cur.fetchone()
    if not row:
        return False
    await publish(video_id, "job.updated", as_job(row))
    return True


async def finish_job(
    workspace_id: UUID,
    video_id: UUID,
    job_id: UUID,
    *,
    error: JobError | None = None,
) -> None:
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute(
            "update jobs set status = %s, pct = case when %s then pct else 100 end,"
            " error = %s, cancellable = false, finished_at = now()"
            " where id = %s and video_id = %s and status = 'running' returning *",
            (
                "failed" if error else "done",
                error is not None,
                Jsonb(error.model_dump()) if error else None,
                job_id,
                video_id,
            ),
        )
        row = await cur.fetchone()
    if row:
        await publish(video_id, "job.updated", as_job(row))
