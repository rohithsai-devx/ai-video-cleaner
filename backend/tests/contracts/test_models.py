"""Tests for the shared Pydantic package in app.contracts.

Literals are checked against the enum labels in every ordered schema migration, so the
Python names cannot drift from the database.
"""

import ast
import re
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from app.auth.schemas import SignUp
from app.contracts import enums
from app.shares.schemas import ShareCreate
from app.videos.schemas import Page, Video

REPO = Path(__file__).resolve().parents[3]
SQL_DIR = REPO / "backend" / "migrations"
MODELS_DIR = Path(__file__).resolve().parents[2] / "app" / "contracts"

# SQL enum name -> the Python Literal alias that must carry the same labels in the same order.
PAIRS: dict[str, Any] = {
    "member_role": enums.MemberRole,
    "video_status": enums.VideoStatus,
    "share_vis": enums.ShareVisibility,
    "share_kind": enums.ShareKind,
}

_ENUM_RE = re.compile(r"create\s+type\s+(\w+)\s+as\s+enum\s*\((.*?)\)\s*;", re.IGNORECASE | re.DOTALL)
_ADD_ENUM_VALUE_RE = re.compile(r"alter\s+type\s+(\w+)\s+add\s+value\s+'([^']+)'", re.IGNORECASE)


def parse_sql_enums(text: str) -> dict[str, tuple[str, ...]]:
    """Parse enum declarations and later labels in SQL statement order."""
    statements = [(m.start(), "create", m) for m in _ENUM_RE.finditer(text)] + [
        (m.start(), "add", m) for m in _ADD_ENUM_VALUE_RE.finditer(text)
    ]
    enums: dict[str, list[str]] = {}
    for _, kind, match in sorted(statements, key=lambda item: item[0]):
        if kind == "create":
            enums[match.group(1)] = re.findall(r"'([^']+)'", match.group(2))
        elif match.group(1) in enums:
            enums[match.group(1)].append(match.group(2))
    return {name: tuple(labels) for name, labels in enums.items()}


def sql_enums() -> dict[str, tuple[str, ...]]:
    files = sorted(path for path in SQL_DIR.glob("[0-9][0-9]_*.sql") if not path.name.endswith("_tests.sql"))
    return parse_sql_enums("\n".join(path.read_text() for path in files))


@pytest.mark.parametrize("sql_name", sorted(PAIRS))
def test_literal_matches_sql_enum(sql_name: str) -> None:
    assert get_args(PAIRS[sql_name]) == sql_enums()[sql_name]


def test_every_sql_enum_is_covered() -> None:
    assert set(PAIRS) == set(sql_enums())


def test_sql_enum_parser_adds_values_and_ignores_owner_changes() -> None:
    sql = """
    create type share_kind as enum ('cleaned');
    alter type share_kind add value 'raw';
    alter type share_kind owner to app_api;
    """

    assert parse_sql_enums(sql) == {"share_kind": ("cleaned", "raw")}


def test_share_create_defaults_to_link() -> None:
    assert ShareCreate().visibility == "link"
    assert ShareCreate().kind == "raw"


def test_page_is_generic_over_items() -> None:
    page = Page[Video].model_validate(
        {
            "items": [
                {
                    "id": "video-1",
                    "workspace_id": "workspace-1",
                    "title": "Quarterly export",
                    "status": "uploaded",
                    "created_at": "2026-10-18T09:00:00Z",
                    "updated_at": "2026-10-18T09:05:00Z",
                }
            ]
        }
    )
    assert page.next_cursor is None
    assert page.items[0].title == "Quarterly export"


def test_sign_up_rejects_short_password_and_bad_email() -> None:
    SignUp(email="user@example.com", password="long-enough-pw")
    with pytest.raises(ValidationError):
        SignUp(email="user@example.com", password="short")
    with pytest.raises(ValidationError):
        SignUp(email="not-an-email", password="long-enough-pw")


def test_contracts_have_no_framework_or_app_imports() -> None:
    """Contracts cross every boundary, so they import no framework, driver or other app package."""
    banned = ("fastapi", "starlette", "psycopg", "redis")
    for path in MODELS_DIR.glob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith(banned), f"{path.name} imports {name}"
                assert not name.startswith("app.") or name.startswith("app.contracts"), (
                    f"{path.name} imports {name}"
                )
