"""Draft and version routes (docs/design/stepwise-editor.md §10). Contracts only until build step 3."""

from uuid import UUID

from fastapi import APIRouter, status

from app.auth import CurrentUser
from app.contracts.errors import InvalidOp, UnsavedChanges
from app.edits.schemas import (
    Checkout,
    DraftPatch,
    DraftPatched,
    DraftView,
    RevBody,
    StaleRev,
    VersionCreate,
    VersionCreated,
    VersionListItem,
    VersionView,
)
from app.shared.errors import NOT_BUILT, Responses, not_built

router = APIRouter(tags=["edits"], responses=NOT_BUILT)

_STALE: Responses = {
    status.HTTP_409_CONFLICT: {"model": StaleRev, "description": "base_rev is not the current rev"}
}


@router.get("/videos/{video_id}/draft")
async def get_draft(video_id: UUID, user_id: CurrentUser) -> DraftView:
    raise not_built()


@router.patch(
    "/videos/{video_id}/draft",
    responses={
        **_STALE,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": InvalidOp, "description": "an op failed validation"},
    },
)
async def patch_draft(video_id: UUID, body: DraftPatch, user_id: CurrentUser) -> DraftPatched:
    """Apply all ops or none, as one new rev (one undo step). Strict compare-and-set on `base_rev`: a user
    write is never rebased (the agent's `apply_ops` tool rebases instead, design §14). `dry_run` writes
    nothing and returns the would-be result."""
    raise not_built()


@router.post("/videos/{video_id}/draft/undo", responses=_STALE)
async def undo_draft(video_id: UUID, body: RevBody, user_id: CurrentUser) -> DraftView:
    raise not_built()


@router.post("/videos/{video_id}/draft/redo", responses=_STALE)
async def redo_draft(video_id: UUID, body: RevBody, user_id: CurrentUser) -> DraftView:
    raise not_built()


@router.post(
    "/videos/{video_id}/draft/checkout",
    responses={
        status.HTTP_409_CONFLICT: {"model": UnsavedChanges, "description": "the draft has unsaved changes"}
    },
)
async def checkout(video_id: UUID, body: Checkout, user_id: CurrentUser) -> DraftView:
    """Load a version into the draft. Restore = checkout then save; branch = checkout then edit."""
    raise not_built()


@router.get("/videos/{video_id}/versions")
async def list_versions(video_id: UUID, user_id: CurrentUser) -> list[VersionListItem]:
    raise not_built()


@router.get("/versions/{version_id}")
async def get_version(version_id: UUID, user_id: CurrentUser) -> VersionView:
    raise not_built()


@router.post("/videos/{video_id}/versions", status_code=status.HTTP_201_CREATED, responses=_STALE)
async def save_version(video_id: UUID, body: VersionCreate, user_id: CurrentUser) -> VersionCreated:
    """Commit the draft as a version whose parent is the draft's base version."""
    raise not_built()
