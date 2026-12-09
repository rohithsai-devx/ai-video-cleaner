"""Chat rows, the one live turn per video, and the append-only event log."""

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, TypeAdapter

from app.agent.seed import draft_prompt
from app.chats.schemas import (
    ChatCreated,
    ChatEvent,
    ChatListItem,
    MessageAccepted,
    MessageCreate,
    TurnStopAccepted,
    UserData,
)
from app.contracts.errors import TurnRunning
from app.contracts.preferences import Preferences
from app.shared.db import Conn, enqueue
from app.shared.errors import ApiProblem, not_found

_EVENTS = TypeAdapter(ChatEvent)
_SAVED = frozenset(
    {
        "user",
        "thinking",
        "assistant",
        "tool_use",
        "tool_result",
        "draft_change",
        "ui_focus",
        "subagent",
        "result",
        "error",
    }
)


def _event(row: dict[str, Any]) -> ChatEvent:
    return _EVENTS.validate_python(
        {
            "seq": row["seq"],
            "chat_id": str(row["chat_id"]),
            "turn_id": None if row["turn_id"] is None else str(row["turn_id"]),
            "at": row["created_at"],
            "type": row["type"],
            "data": row["data"],
        }
    )


async def _chat(conn: Conn, chat_id: UUID) -> dict[str, Any]:
    row = await (
        await conn.execute("select id, workspace_id, video_id from chats where id = %s", (chat_id,))
    ).fetchone()
    if row is None:
        raise not_found("chat")
    return row


async def _live(conn: Conn, video_id: UUID) -> dict[str, Any] | None:
    return await (
        await conn.execute(
            "select id, chat_id from agent_turns where video_id = %s and status in ('queued', 'running')",
            (video_id,),
        )
    ).fetchone()


async def append_event(
    conn: Conn,
    *,
    workspace_id: UUID,
    chat_id: UUID,
    video_id: UUID,
    turn_id: UUID | None,
    type: str,
    data: BaseModel,
) -> ChatEvent:
    if type not in _SAVED:
        raise ValueError(f"{type} is not a saved chat event")
    row = await (
        await conn.execute(
            """with bump as (
                 update chats set next_seq = next_seq + 1 where id = %s returning next_seq
               )
               insert into chat_events (workspace_id, chat_id, video_id, turn_id, seq, type, data)
               select %s, %s, %s, %s, next_seq, %s, %s from bump
               returning seq, created_at""",
            (
                chat_id,
                workspace_id,
                chat_id,
                video_id,
                turn_id,
                type,
                Jsonb(data.model_dump(mode="json")),
            ),
        )
    ).fetchone()
    assert row is not None
    return _event(
        {
            **row,
            "chat_id": chat_id,
            "turn_id": turn_id,
            "type": type,
            "data": data.model_dump(mode="json"),
        }
    )


async def create_chat(conn: Conn, video_id: UUID) -> ChatCreated:
    row = await (
        await conn.execute(
            """insert into chats (workspace_id, video_id, title, created_by)
               select workspace_id, id, left(title, 120), app.uid() from videos where id = %s
               returning id""",
            (video_id,),
        )
    ).fetchone()
    if row is None:
        raise not_found("video")
    return ChatCreated(chat_id=str(row["id"]))


async def list_chats(conn: Conn, video_id: UUID) -> list[ChatListItem]:
    if await (await conn.execute("select id from videos where id = %s", (video_id,))).fetchone() is None:
        raise not_found("video")
    rows = await (
        await conn.execute(
            "select id, title, created_at from chats where video_id = %s order by created_at",
            (video_id,),
        )
    ).fetchall()
    return [
        ChatListItem(chat_id=str(row["id"]), title=row["title"], created_at=row["created_at"]) for row in rows
    ]


async def list_events(conn: Conn, chat_id: UUID, after: int) -> list[ChatEvent]:
    await _chat(conn, chat_id)
    rows = await (
        await conn.execute(
            "select * from chat_events where chat_id = %s and seq > %s order by seq",
            (chat_id, after),
        )
    ).fetchall()
    return [_event(row) for row in rows]


async def stop_turn(conn: Conn, turn_id: UUID) -> TurnStopAccepted:
    row = await (
        await conn.execute(
            """update agent_turns set stop_requested = true
               where id = %s and status in ('queued', 'running') returning id""",
            (turn_id,),
        )
    ).fetchone()
    if (
        row is None
        and await (await conn.execute("select id from agent_turns where id = %s", (turn_id,))).fetchone()
        is None
    ):
        raise not_found("turn")
    return TurnStopAccepted(turn_id=str(turn_id))


async def _open_turn(conn: Conn, chat: dict[str, Any]) -> UUID:
    rev = await (
        await conn.execute("select rev from edit_drafts where video_id = %s", (chat["video_id"],))
    ).fetchone()
    row = await (
        await conn.execute(
            """insert into agent_turns (workspace_id, video_id, chat_id, status, kind, base_rev)
               values (%s, %s, %s, 'queued', 'chat', %s) returning id""",
            (chat["workspace_id"], chat["video_id"], chat["id"], None if rev is None else rev["rev"]),
        )
    ).fetchone()
    assert row is not None
    return row["id"]


async def post_message(conn: Conn, chat_id: UUID, body: MessageCreate) -> tuple[MessageAccepted, ChatEvent]:
    chat = await _chat(conn, chat_id)
    live = await _live(conn, chat["video_id"])
    if live is not None and (not body.steer or live["chat_id"] != chat_id):
        raise _turn_running(live)
    data = UserData(text=body.text, mentions=body.mentions, view=body.view, steer=body.steer)
    if live is None:
        try:
            async with conn.transaction():
                turn_id = await _open_turn(conn, chat)
                event = await append_event(
                    conn,
                    workspace_id=chat["workspace_id"],
                    chat_id=chat_id,
                    video_id=chat["video_id"],
                    turn_id=turn_id,
                    type="user",
                    data=data,
                )
                await _enqueue(conn, chat, turn_id)
        except UniqueViolation:
            live = await _live(conn, chat["video_id"])
            if live is None:
                raise
            raise _turn_running(live) from None
        else:
            assert event.seq is not None
            return MessageAccepted(turn_id=str(turn_id), seq=event.seq), event
    event = await append_event(
        conn,
        workspace_id=chat["workspace_id"],
        chat_id=chat_id,
        video_id=chat["video_id"],
        turn_id=live["id"],
        type="user",
        data=data,
    )
    assert event.seq is not None
    return MessageAccepted(turn_id=str(live["id"]), seq=event.seq), event


def _turn_running(live: dict[str, Any]) -> ApiProblem:
    return ApiProblem(
        409,
        TurnRunning(
            message="A turn is already running.", turn_id=str(live["id"]), chat_id=str(live["chat_id"])
        ),
    )


async def _enqueue(conn: Conn, chat: dict[str, Any], turn_id: UUID) -> None:
    # The relay reads payload.job_id. For this queue that id is the turn, not a jobs row.
    await enqueue(
        conn,
        workspace_id=chat["workspace_id"],
        video_id=chat["video_id"],
        entity_id=turn_id,
        queue="agent",
        stage="turn",
        attempt=1,
        payload={"job_id": str(turn_id)},
    )


async def ensure_draft_turn(conn: Conn, workspace_id: UUID, video_id: UUID) -> UUID:
    """Queue turn 0 once. A redelivered preprocess finds the turn it already wrote."""
    existing = await (
        await conn.execute(
            "select id from agent_turns where video_id = %s and kind = 'draft'",
            (video_id,),
        )
    ).fetchone()
    if existing is not None:
        return existing["id"]
    video = await (await conn.execute("select title from videos where id = %s", (video_id,))).fetchone()
    assert video is not None
    chat = await (
        await conn.execute(
            "insert into chats (workspace_id, video_id, title) values (%s, %s, %s) returning id",
            (workspace_id, video_id, video["title"][:120]),
        )
    ).fetchone()
    assert chat is not None
    return await queue_draft_turn(conn, workspace_id, video_id, chat["id"])


async def queue_draft_turn(conn: Conn, workspace_id: UUID, video_id: UUID, chat_id: UUID) -> UUID:
    """Write the draft prompt as a user message on ``chat_id`` and queue the draft turn that answers it."""
    video = await (
        await conn.execute("select intent, settings from videos where id = %s", (video_id,))
    ).fetchone()
    assert video is not None
    rev = await (
        await conn.execute("select rev from edit_drafts where video_id = %s", (video_id,))
    ).fetchone()
    turn = await (
        await conn.execute(
            """insert into agent_turns (workspace_id, video_id, chat_id, status, kind, base_rev)
               values (%s, %s, %s, 'queued', 'draft', %s) returning id""",
            (workspace_id, video_id, chat_id, None if rev is None else rev["rev"]),
        )
    ).fetchone()
    assert turn is not None
    prefs = Preferences.model_validate(video["settings"])
    await append_event(
        conn,
        workspace_id=workspace_id,
        chat_id=chat_id,
        video_id=video_id,
        turn_id=turn["id"],
        type="user",
        data=UserData(text=draft_prompt(video["intent"], prefs.cleanup), mentions=[], steer=False),
    )
    await _enqueue(conn, {"workspace_id": workspace_id, "video_id": video_id}, turn["id"])
    return turn["id"]
