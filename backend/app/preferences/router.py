"""Preferences routes (docs/design/stepwise-editor.md §10). Contracts only until build step 3."""

from uuid import UUID

from fastapi import APIRouter

from app.auth import CurrentUser
from app.preferences.schemas import Preferences
from app.shared.errors import NOT_BUILT, not_built

router = APIRouter(tags=["preferences"], responses=NOT_BUILT)


@router.get("/workspaces/{workspace_id}/preferences")
async def get_preferences(workspace_id: UUID, user_id: CurrentUser) -> Preferences:
    """The caller's preferences in this workspace; defaults when they have none saved."""
    raise not_built()


@router.put("/workspaces/{workspace_id}/preferences")
async def put_preferences(workspace_id: UUID, body: Preferences, user_id: CurrentUser) -> Preferences:
    raise not_built()
