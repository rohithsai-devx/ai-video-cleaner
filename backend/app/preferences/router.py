"""Workspace-scoped preferences for the authenticated user."""

from uuid import UUID

from fastapi import APIRouter
from psycopg.types.json import Jsonb

from app.auth import CurrentUser
from app.preferences.schemas import Preferences
from app.shared.db import Conn, tenant_tx
from app.shared.errors import not_found

router = APIRouter(tags=["preferences"])


async def _require_workspace(conn: Conn, workspace_id: UUID, user_id: UUID) -> None:
    cur = await conn.execute(
        "select 1 from workspace_members where workspace_id = %s and user_id = %s",
        (workspace_id, user_id),
    )
    if await cur.fetchone() is None:
        raise not_found("workspace")


@router.get("/workspaces/{workspace_id}/preferences")
async def get_preferences(workspace_id: UUID, user_id: CurrentUser) -> Preferences:
    async with tenant_tx(user_id) as conn:
        await _require_workspace(conn, workspace_id, user_id)
        cur = await conn.execute(
            "select prefs from user_preferences where workspace_id = %s and user_id = %s",
            (workspace_id, user_id),
        )
        row = await cur.fetchone()
    return Preferences.model_validate(row["prefs"]) if row else Preferences()


@router.put("/workspaces/{workspace_id}/preferences")
async def put_preferences(workspace_id: UUID, body: Preferences, user_id: CurrentUser) -> Preferences:
    async with tenant_tx(user_id) as conn:
        await _require_workspace(conn, workspace_id, user_id)
        await conn.execute(
            """insert into user_preferences (workspace_id, user_id, prefs) values (%s, %s, %s)
               on conflict (workspace_id, user_id) do update set prefs = excluded.prefs""",
            (workspace_id, user_id, Jsonb(body.model_dump(mode="json"))),
        )
    return body
