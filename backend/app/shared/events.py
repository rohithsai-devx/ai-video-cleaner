"""Redis pub/sub for video events. Publish only after the transaction that caused the event commits."""

import json
import logging
from uuid import UUID

import redis.asyncio as aioredis
from pydantic import BaseModel

from app.shared.config import get_settings

log = logging.getLogger(__name__)

Event = tuple[str, BaseModel]  # (SSE event name, payload); publish after commit

_redis: aioredis.Redis | None = None


def channel(video_id: UUID | str) -> str:
    return f"video:{video_id}"


def chat_channel(chat_id: UUID | str) -> str:
    return f"chat:{chat_id}"


def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.Redis.from_url(get_settings().redis_url)
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


def encode(event: str, data: BaseModel) -> str:
    return json.dumps({"event": event, "data": data.model_dump(mode="json")})


async def publish(video_id: UUID | str, event: str, data: BaseModel) -> None:
    """Best effort: a client that reconnects refetches status, so a lost event is not fatal."""
    try:
        await get_redis().publish(channel(video_id), encode(event, data))
    except Exception:  # noqa: BLE001 - events are best-effort by design
        log.warning("publish %s for video %s failed", event, video_id, exc_info=True)


async def publish_chat(chat_id: UUID | str, event: BaseModel) -> None:
    """Best effort. A client that reconnects reads saved events, so a lost frame is not fatal."""
    try:
        await get_redis().publish(chat_channel(chat_id), event.model_dump_json())
    except Exception:  # noqa: BLE001 - events are best-effort by design
        log.warning("publish chat %s failed", chat_id, exc_info=True)


async def publish_all(video_id: UUID | str, events: list[Event]) -> None:
    """Publish in order after commit. Best effort: publish() swallows failures, so this never raises."""
    for name, payload in events:
        await publish(video_id, name, payload)
