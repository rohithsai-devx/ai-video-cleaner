"""Share request and response models."""

from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.contracts.enums import ShareKind, ShareVisibility
from app.contracts.model import ApiModel

SLUG_PATTERN = r"^[A-Za-z0-9_-]{10,32}$"


class ShareCreate(ApiModel):
    kind: ShareKind = "raw"
    # The saved version a cleaned share plays (its mp4_1080 render is queued if missing); unused for raw.
    version_id: UUID | None = None
    visibility: ShareVisibility = "link"
    expires_at: datetime | None = None


class ShareCreated(ApiModel):
    slug: str = Field(pattern=SLUG_PATTERN)
    url: str
    kind: ShareKind


class ShareLink(ApiModel):
    slug: str = Field(pattern=SLUG_PATTERN)
    url: str
    kind: ShareKind
    version_id: str | None = None
    created_at: datetime


class SharePublic(ApiModel):
    title: str
    playback_url: str
    poster_url: str | None = None
