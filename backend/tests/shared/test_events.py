"""publish_all: events go out in order, and a Redis failure is logged, never raised."""

import uuid
from typing import Any

import pytest
from pydantic import BaseModel

from app.shared import events

pytestmark = pytest.mark.asyncio(loop_scope="session")


class _Recorder:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    async def publish(self, channel: str, message: str) -> int:
        if self.fail:
            raise ConnectionError("redis is down")
        import json

        self.calls.append((channel, json.loads(message)["event"]))
        return 1


@pytest.fixture
def redis_stub(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(recorder: _Recorder) -> _Recorder:
        monkeypatch.setattr(events, "get_redis", lambda: recorder)
        return recorder

    return install


class _Status(BaseModel):
    status: str


def _three_events() -> list[events.Event]:
    return [
        ("video.status", _Status(status="processing")),
        ("chat.event", _Status(status="thinking")),
        ("draft.changed", _Status(status="ready")),
    ]


async def test_publish_all_keeps_order(redis_stub: Any) -> None:
    video_id = uuid.uuid4()
    rec = redis_stub(_Recorder())
    await events.publish_all(video_id, _three_events())
    channel = f"video:{video_id}"
    assert rec.calls == [(channel, "video.status"), (channel, "chat.event"), (channel, "draft.changed")]


async def test_publish_all_empty_list_publishes_nothing(redis_stub: Any) -> None:
    rec = redis_stub(_Recorder())
    await events.publish_all(uuid.uuid4(), [])
    assert rec.calls == []


async def test_redis_failure_does_not_raise(redis_stub: Any) -> None:
    rec = redis_stub(_Recorder(fail=True))
    # every event is attempted and every failure is swallowed
    await events.publish_all(uuid.uuid4(), _three_events())
    assert rec.calls == []
