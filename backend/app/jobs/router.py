"""Read or cancel a durable job through the tenant's workspace."""

from uuid import UUID

from fastapi import APIRouter, status

from app.auth import CurrentUser
from app.contracts.errors import NotCancellable
from app.jobs.schemas import Job
from app.shared.db import tenant_tx
from app.shared.errors import ApiProblem, not_found
from app.shared.events import publish
from app.shared.job_state import as_job

router = APIRouter(tags=["jobs"])


@router.get("/jobs/{job_id}")
async def get_job(job_id: UUID, user_id: CurrentUser) -> Job:
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute("select * from jobs where id = %s", (job_id,))
        row = await cur.fetchone()
    if row is None:
        raise not_found("job")
    return as_job(row)


@router.post(
    "/jobs/{job_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_409_CONFLICT: {"model": NotCancellable, "description": "the job can no longer be stopped"}
    },
)
async def cancel_job(job_id: UUID, user_id: CurrentUser) -> Job:
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute("select * from jobs where id = %s for update", (job_id,))
        row = await cur.fetchone()
        if row is None:
            raise not_found("job")
        job = as_job(row)
        if job.status == "cancelled":
            return job
        if not job.cancellable or job.status not in ("queued", "running"):
            raise ApiProblem(
                status.HTTP_409_CONFLICT,
                NotCancellable(message="This job can no longer be stopped.", status=job.status),
            )
        cur = await conn.execute(
            """update jobs set status = 'cancelled', cancellable = false, finished_at = now()
               where id = %s returning *""",
            (job_id,),
        )
        cancelled = await cur.fetchone()
        assert cancelled is not None
        job = as_job(cancelled)
        if job.kind == "voice":
            await conn.execute(
                """update voice_clips set status = 'failed', error = 'Synthesis cancelled.'
                   where job_id = %s and status = 'pending'""",
                (job_id,),
            )
    await publish(row["video_id"], "job.updated", job)
    return job
