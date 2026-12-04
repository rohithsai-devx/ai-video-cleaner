"""Literal aliases for the Postgres enums in backend/migrations/01_schema.sql.

Each alias lists exactly the enum labels, in the same order. tests/contracts/test_models.py parses the
SQL file and fails if they drift.
"""

from typing import Literal

MemberRole = Literal["owner", "admin", "member"]
VideoStatus = Literal["uploading", "uploaded", "processing", "drafting", "ready", "failed"]
ShareVisibility = Literal["private", "workspace", "link"]
ShareKind = Literal["cleaned", "raw"]

__all__ = ["MemberRole", "ShareKind", "ShareVisibility", "VideoStatus"]
