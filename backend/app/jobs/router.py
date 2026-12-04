"""Job routes (docs/design/stepwise-editor.md §10 Jobs). Contracts only until build step 3."""

from uuid import UUID

from fastapi import APIRouter, status

from app.auth import CurrentUser
from app.contracts.errors import NotCancellable
from app.jobs.schemas import Job
from app.shared.errors import NOT_BUILT, not_built

router = APIRouter(tags=["jobs"], responses=NOT_BUILT)


@router.get("/jobs/{job_id}")
async def get_job(job_id: UUID, user_id: CurrentUser) -> Job:
    raise not_built()


@router.post(
    "/jobs/{job_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_409_CONFLICT: {"model": NotCancellable, "description": "the job can no longer be stopped"}
    },
)
async def cancel_job(job_id: UUID, user_id: CurrentUser) -> Job:
    """Idempotent: cancelling a cancelled job returns it again. A job past its point of no return answers
    409 `not_cancellable` with its current status."""
    raise not_built()
