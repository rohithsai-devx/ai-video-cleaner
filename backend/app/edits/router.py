"""Draft and version routes (docs/design/stepwise-editor.md §10)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, status

from app.auth import CurrentUser
from app.contracts.errors import InvalidOp, UnsavedChanges
from app.edits import service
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
from app.shared import events
from app.shared.db import Conn, tenant_tx
from app.shared.errors import Responses
from app.shared.storage import GcsStorage, StorageDep
from app.videos.schemas import DraftChangedData

router = APIRouter(tags=["edits"])


@asynccontextmanager
async def _edit_tx(user_id: UUID, storage: GcsStorage) -> AsyncIterator[Conn]:
    try:
        async with tenant_tx(user_id) as conn:
            yield conn
    except service.StaleDraft as exc:
        raise await exc.problem(storage) from exc


async def _notify(video_id: UUID, rev: int) -> None:
    await events.publish(video_id, "draft.changed", DraftChangedData(rev=rev, by="user"))


_STALE: Responses = {
    status.HTTP_409_CONFLICT: {"model": StaleRev, "description": "base_rev is not the current rev"}
}


@router.get("/videos/{video_id}/draft")
async def get_draft(video_id: UUID, user_id: CurrentUser, storage: StorageDep) -> DraftView:
    async with tenant_tx(user_id) as conn:
        snapshot = await service.get_draft(conn, video_id)
    return await snapshot.build(storage)


@router.patch(
    "/videos/{video_id}/draft",
    responses={
        **_STALE,
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": InvalidOp, "description": "an op failed validation"},
    },
)
async def patch_draft(
    video_id: UUID, body: DraftPatch, user_id: CurrentUser, storage: StorageDep
) -> DraftPatched:
    """Apply all ops or none, as one new rev (one undo step). Strict compare-and-set on `base_rev`: a user
    write is never rebased (the agent's `apply_ops` tool rebases instead, design §14). `dry_run` writes
    nothing and returns the would-be result."""
    async with _edit_tx(user_id, storage) as conn:
        snapshot = await service.patch_draft(conn, video_id, body)
    if not body.dry_run:
        await _notify(video_id, snapshot.rev)
    return await snapshot.build(storage)


async def _step(
    video_id: UUID, body: RevBody, user_id: UUID, storage: GcsStorage, direction: Literal[-1, 1]
) -> DraftView:
    async with _edit_tx(user_id, storage) as conn:
        snapshot = await service.step_history(conn, video_id, body.base_rev, direction)
    if snapshot.row["rev"] != body.base_rev:
        await _notify(video_id, snapshot.row["rev"])
    return await snapshot.build(storage)


@router.post("/videos/{video_id}/draft/undo", responses=_STALE)
async def undo_draft(video_id: UUID, body: RevBody, user_id: CurrentUser, storage: StorageDep) -> DraftView:
    return await _step(video_id, body, user_id, storage, -1)


@router.post("/videos/{video_id}/draft/redo", responses=_STALE)
async def redo_draft(video_id: UUID, body: RevBody, user_id: CurrentUser, storage: StorageDep) -> DraftView:
    return await _step(video_id, body, user_id, storage, 1)


@router.post(
    "/videos/{video_id}/draft/checkout",
    responses={
        status.HTTP_409_CONFLICT: {"model": UnsavedChanges, "description": "the draft has unsaved changes"}
    },
)
async def checkout(video_id: UUID, body: Checkout, user_id: CurrentUser, storage: StorageDep) -> DraftView:
    """Load a version into the draft. Restore = checkout then save; branch = checkout then edit."""
    async with tenant_tx(user_id) as conn:
        snapshot = await service.checkout(conn, video_id, body.version_id, body.discard)
    await _notify(video_id, snapshot.row["rev"])
    return await snapshot.build(storage)


@router.get("/videos/{video_id}/versions")
async def list_versions(video_id: UUID, user_id: CurrentUser) -> list[VersionListItem]:
    async with tenant_tx(user_id) as conn:
        return await service.list_versions(conn, video_id)


@router.get("/versions/{version_id}")
async def get_version(version_id: UUID, user_id: CurrentUser, storage: StorageDep) -> VersionView:
    async with tenant_tx(user_id) as conn:
        meta, inputs = await service.get_version(conn, version_id)
    ((doc, playback, _),) = await inputs.build(storage)
    return VersionView.model_validate({**meta, "doc": doc, "playback": playback})


@router.post("/videos/{video_id}/versions", status_code=status.HTTP_201_CREATED, responses=_STALE)
async def save_version(
    video_id: UUID, body: VersionCreate, user_id: CurrentUser, storage: StorageDep
) -> VersionCreated:
    """Commit the draft as a version whose parent is the draft's base version."""
    async with _edit_tx(user_id, storage) as conn:
        return await service.save_version(conn, video_id, body.base_rev, body.name, user_id)
