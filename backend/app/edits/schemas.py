"""Draft and version request and response models. The doc, ops and plan live in app.contracts.editdoc."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.contracts.editdoc import EditDocView, Issue, MediaView, Op, PlaybackPlan
from app.contracts.errors import ApiError
from app.contracts.model import ApiModel

Author = Literal["agent", "user"]


class DraftView(ApiModel):
    rev: int
    base_version_id: str | None  # the version the draft was opened from; null only before v1 exists
    dirty: bool  # changed since base_version_id
    # Undo and redo walk a cursor over the draft's history; each step writes a new rev. A fresh edit
    # drops everything after the cursor (design §11).
    can_undo: bool
    can_redo: bool
    doc: EditDocView
    playback: PlaybackPlan
    media: MediaView
    issues: list[Issue]  # every current issue, so a read always carries the doc's state (design §9)


class DraftPatch(ApiModel):
    base_rev: int = Field(ge=0)
    ops: list[Op] = Field(min_length=1, max_length=200)
    # true: validate and apply in memory, return the would-be result with placeholder ids ("new:0", ...),
    # write nothing and leave rev unchanged
    dry_run: bool = False


class Created(ApiModel):
    temp_id: str  # the op's temp_id, or "op:<index>" when the op gave none
    id: str  # the server-assigned id; a placeholder "new:<n>" in a dry run


class WriteIssues(ApiModel):
    introduced: list[Issue]  # issues this batch caused: react to these
    existing: list[Issue]  # issues that were there before and still are


class DraftPatched(ApiModel):
    rev: int  # the new rev; unchanged in a dry run
    dry_run: bool
    doc: EditDocView
    playback: PlaybackPlan
    changed: list[str]  # ids touched, including ids of new items, in op order
    created: list[Created]
    issues: WriteIssues


class Conflict(ApiModel):
    """An item both this write and a newer write changed. `id` is an item id or a doc-level resource:
    "clip_order", "voice", "captions", "audio", "crop", "cursor", "background"."""

    id: str
    fields: list[str] | None = None  # the fields the newer write changed, when known


class StaleRev(ApiError):
    """409: the write named a `base_rev` that is no longer current. Carries the current draft so the client
    can show what changed and retry without another round trip. `conflicts` lists the items this write
    touches that changed since `base_rev`; empty means it can be re-sent on `rev` unchanged."""

    code: Literal["stale_rev"] = "stale_rev"  # pyright: ignore[reportIncompatibleVariableOverride]
    rev: int
    conflicts: list[Conflict]
    draft: DraftView


class RevBody(ApiModel):
    base_rev: int = Field(ge=0)


class Checkout(ApiModel):
    version_id: UUID
    discard: bool = False  # true drops unsaved draft changes; false answers 409 unsaved_changes


class VersionSummary(ApiModel):
    """What changed against the parent version (all zero/false for a root)."""

    clips_added: int
    clips_removed: int
    length_delta_s: float
    lines_edited: int
    voice_changed: bool
    captions_changed: bool
    effects_changed: bool


class VersionListItem(ApiModel):
    id: str
    n: int  # display number: v1, v2, ...
    parent_id: str | None
    name: str
    author: Author
    created_at: datetime
    summary: VersionSummary


class VersionView(ApiModel):
    id: str
    n: int
    parent_id: str | None
    name: str
    author: Author
    created_at: datetime
    doc: EditDocView
    playback: PlaybackPlan


class VersionCreate(ApiModel):
    base_rev: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=80)


class VersionCreated(ApiModel):
    id: str
    n: int
