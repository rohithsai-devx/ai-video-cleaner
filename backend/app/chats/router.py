"""Chat and turn routes (docs/design/stepwise-editor.md §10)."""

import json
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, status
from pydantic import TypeAdapter, ValidationError
from sse_starlette.event import ServerSentEvent
from sse_starlette.sse import EventSourceResponse

from app.auth import CurrentUser
from app.chats import service
from app.chats.schemas import (
    ChatCreated,
    ChatEvent,
    ChatListItem,
    MessageAccepted,
    MessageCreate,
    TurnStopAccepted,
)
from app.contracts.errors import TurnRunning
from app.shared import events
from app.shared.db import tenant_tx

router = APIRouter(tags=["chats"])
_CHAT = TypeAdapter(ChatEvent)


@router.post("/videos/{video_id}/chats", status_code=status.HTTP_201_CREATED)
async def create_chat(video_id: UUID, user_id: CurrentUser) -> ChatCreated:
    async with tenant_tx(user_id) as conn:
        return await service.create_chat(conn, video_id)


@router.get("/videos/{video_id}/chats")
async def list_chats(video_id: UUID, user_id: CurrentUser) -> list[ChatListItem]:
    async with tenant_tx(user_id) as conn:
        return await service.list_chats(conn, video_id)


@router.post(
    "/chats/{chat_id}/messages",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_409_CONFLICT: {"model": TurnRunning, "description": "a turn runs and steer is false"}
    },
)
async def post_message(chat_id: UUID, body: MessageCreate, user_id: CurrentUser) -> MessageAccepted:
    async with tenant_tx(user_id) as conn:
        accepted, event = await service.post_message(conn, chat_id, body)
    await events.publish_chat(chat_id, event)
    return accepted


@router.get("/chats/{chat_id}/events")
async def list_events(
    chat_id: UUID, user_id: CurrentUser, after: Annotated[int, Query(ge=0)] = 0
) -> list[ChatEvent]:
    """Saved events with seq > after, oldest first."""
    async with tenant_tx(user_id) as conn:
        return await service.list_events(conn, chat_id, after)


@router.get("/chats/{chat_id}/stream", response_model=ChatEvent)
async def stream_events(
    chat_id: UUID,
    user_id: CurrentUser,
    last_event_id: Annotated[int | None, Header(alias="Last-Event-ID")] = None,
) -> EventSourceResponse:
    """Server-sent events: `event: <type>`, `id: <seq>` for saved events, `data: <ChatEvent>`."""
    async with tenant_tx(user_id) as conn:
        saved = await service.list_events(conn, chat_id, last_event_id or 0)

    async def stream() -> AsyncIterator[ServerSentEvent]:
        for event in saved:
            yield _frame(event)
        async with events.get_redis().pubsub() as subscriber:
            await subscriber.subscribe(events.chat_channel(chat_id))
            async for message in subscriber.listen():
                if message["type"] != "message":
                    continue
                raw = message["data"]
                try:
                    event = _CHAT.validate_json(raw if isinstance(raw, str) else raw.decode())
                except (ValidationError, UnicodeError, json.JSONDecodeError):
                    continue
                yield _frame(event)

    return EventSourceResponse(stream(), send_timeout=30)


def _frame(event: ChatEvent) -> ServerSentEvent:
    return ServerSentEvent(
        id=None if event.seq is None else str(event.seq),
        event=event.type,
        data=event.model_dump_json(),
    )


@router.post("/turns/{turn_id}/stop", status_code=status.HTTP_202_ACCEPTED)
async def stop_turn(turn_id: UUID, user_id: CurrentUser) -> TurnStopAccepted:
    async with tenant_tx(user_id) as conn:
        return await service.stop_turn(conn, turn_id)
