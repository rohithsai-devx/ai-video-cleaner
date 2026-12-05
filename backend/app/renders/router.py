"""Queue a saved edit for export and retrieve its job and download URL."""

from uuid import UUID

from fastapi import APIRouter, status

from app.auth import CurrentUser
from app.renders.schemas import Render, RenderCreate, RenderQueued
from app.renders.service import FORMATS, queue_render
from app.shared.db import tenant_tx
from app.shared.errors import not_found
from app.shared.job_state import as_job
from app.shared.storage import StorageDep

router = APIRouter(tags=["renders"])


@router.post("/videos/{video_id}/renders", status_code=status.HTTP_202_ACCEPTED)
async def create_render(video_id: UUID, body: RenderCreate, user_id: CurrentUser) -> RenderQueued:
    async with tenant_tx(user_id) as conn:
        return await queue_render(conn, video_id=video_id, version_id=body.version_id, preset=body.preset)


@router.get("/renders/{render_id}")
async def get_render(render_id: UUID, user_id: CurrentUser, storage: StorageDep) -> Render:
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute(
            """select j.*, r.version_id, r.preset, r.uri
               from renders r join jobs j on j.id = r.job_id where r.id = %s""",
            (render_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise not_found("render")
    job = as_job(row)
    url = None
    if job.status == "done":
        extension, _ = FORMATS[row["preset"]]
        [url] = await storage.sign(row["uri"], download_names=[f"edited-video.{extension}"])
    return Render(
        id=str(render_id), version_id=str(row["version_id"]), preset=row["preset"], job=job, url=url
    )
