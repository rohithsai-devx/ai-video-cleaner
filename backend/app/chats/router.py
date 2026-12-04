"""Chat and turn routes (docs/design/stepwise-editor.md §10). Contracts only until build step 4."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, status

from app.auth import CurrentUser
from app.chats.schemas import (
    ChatCreated,
    ChatEvent,
    ChatListItem,
    MessageAccepted,
    MessageCreate,
    TurnStopAccepted,
)
from app.contracts.errors import TurnRunning
from app.shared.errors import NOT_BUILT, not_built

router = APIRouter(tags=["chats"], responses=NOT_BUILT)


@router.post("/videos/{video_id}/chats", status_code=status.HTTP_201_CREATED)
async def create_chat(video_id: UUID, user_id: CurrentUser) -> ChatCreated:
    raise not_built()


@router.get("/videos/{video_id}/chats")
async def list_chats(video_id: UUID, user_id: CurrentUser) -> list[ChatListItem]:
    raise not_built()


@router.post(
    "/chats/{chat_id}/messages",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_409_CONFLICT: {"model": TurnRunning, "description": "a turn runs and steer is false"}
    },
)
async def post_message(chat_id: UUID, body: MessageCreate, user_id: CurrentUser) -> MessageAccepted:
    raise not_built()


@router.get("/chats/{chat_id}/events")
async def list_events(
    chat_id: UUID, user_id: CurrentUser, after: Annotated[int, Query(ge=0)] = 0
) -> list[ChatEvent]:
    """Saved events with seq > after, oldest first."""
    raise not_built()


@router.get("/chats/{chat_id}/stream", response_model=ChatEvent)
async def stream_events(
    chat_id: UUID,
    user_id: CurrentUser,
    last_event_id: Annotated[int | None, Header(alias="Last-Event-ID")] = None,
) -> None:
    """Server-sent events: frames are `event: <type>`, `id: <seq>` (saved events only), `data: <ChatEvent>`.
    Saved events after Last-Event-ID are replayed first, then live ones follow."""
    raise not_built()


@router.post("/turns/{turn_id}/stop", status_code=status.HTTP_202_ACCEPTED)
async def stop_turn(turn_id: UUID, user_id: CurrentUser) -> TurnStopAccepted:
    raise not_built()
