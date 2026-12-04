"""Render routes (docs/design/stepwise-editor.md §10). Contracts only until build step 3."""

from uuid import UUID

from fastapi import APIRouter, status

from app.auth import CurrentUser
from app.renders.schemas import Render, RenderCreate, RenderQueued
from app.shared.errors import NOT_BUILT, not_built

router = APIRouter(tags=["renders"], responses=NOT_BUILT)


@router.post("/videos/{video_id}/renders", status_code=status.HTTP_202_ACCEPTED)
async def create_render(video_id: UUID, body: RenderCreate, user_id: CurrentUser) -> RenderQueued:
    raise not_built()


@router.get("/renders/{render_id}")
async def get_render(render_id: UUID, user_id: CurrentUser) -> Render:
    raise not_built()
