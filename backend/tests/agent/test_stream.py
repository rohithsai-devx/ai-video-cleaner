"""Stream events reach the chat before the turn ends, and a model call is charged."""

import json
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr

from app.agent.run import _close, publish_stream_event, turn_should_stop
from app.providers.chat import chat_model
from app.shared import db
from app.shared.config import Settings, get_settings
from tests.factories import _user


class _Chunk:
    def __init__(self, content: str) -> None:
        self.content = content


class _Output:
    def __init__(self, content: str, tokens: int) -> None:
        self.content = content
        self.tool_calls = None
        self.usage_metadata = {"total_tokens": tokens}


async def test_text_and_the_tool_name_publish_before_the_turn_ends() -> None:
    published: list[object] = []
    saved: list[tuple[str, object]] = []
    phases: list[str] = []

    async def publish(_chat_id: object, event: object) -> None:
        published.append(event)

    async def save(kind: str, data: object) -> None:
        saved.append((kind, data))

    async def phase(name: str) -> None:
        phases.append(name)

    chat_id = uuid4()
    turn_id = uuid4()
    spent = {"usd": 0.0, "tokens": 0.0}
    final = [""]
    with patch("app.agent.run.events.publish_chat", publish):
        await publish_stream_event(
            {"event": "on_chat_model_stream", "data": {"chunk": _Chunk("Trimmed ")}},
            chat_id=chat_id,
            turn_id=turn_id,
            spent=spent,
            usd_per_million=5.0,
            model_name="gpt-test",
            record=_unused_record,
            save=save,
            phase=phase,
            final_box=final,
        )
        await publish_stream_event(
            {
                "event": "on_tool_start",
                "name": "get_draft",
                "run_id": "call-1",
                "data": {"input": {}},
            },
            chat_id=chat_id,
            turn_id=turn_id,
            spent=spent,
            usd_per_million=5.0,
            model_name="gpt-test",
            record=_unused_record,
            save=save,
            phase=phase,
            final_box=final,
        )
    first = published[0]
    assert first.type == "text_delta"  # type: ignore[attr-defined]
    assert first.data.delta == "Trimmed "  # type: ignore[attr-defined]
    assert phases == ["running-tool"]
    assert saved[0][0] == "tool_use"
    assert saved[0][1].label == "Read the draft"  # type: ignore[attr-defined]
    assert final == [""]


async def test_a_model_call_is_charged_and_the_cap_stops_the_turn() -> None:
    recorded: list[tuple[str, int, float]] = []

    async def record(name: str, tokens: int, cost: float) -> None:
        recorded.append((name, tokens, cost))

    spent = {"usd": 0.0, "tokens": 0.0}
    final = [""]
    await publish_stream_event(
        {"event": "on_chat_model_end", "data": {"output": _Output("Kept the demo.", 1_000_000)}},
        chat_id=uuid4(),
        turn_id=uuid4(),
        spent=spent,
        usd_per_million=5.0,
        model_name="gpt-test",
        record=record,
        save=_unused_save,
        phase=_unused_phase,
        final_box=final,
    )
    assert recorded == [("gpt-test", 1_000_000, 5.0)]
    assert spent["tokens"] == 1_000_000
    assert spent["usd"] == 5.0
    assert final == ["Kept the demo."]
    assert turn_should_stop(False, spent["usd"], 2.0)
    assert not turn_should_stop(False, 1.5, 2.0)


async def _unused_record(_name: str, _tokens: int, _cost: float) -> None:
    return None


async def _unused_save(_kind: str, _data: object) -> None:
    return None


async def _unused_phase(_name: str) -> None:
    return None


def _openai_stream(request: httpx.Request) -> httpx.Response:
    """Chat completions streaming like OpenAI: the usage chunk comes only when it was asked for."""
    body = json.loads(request.content)
    assert body["stream"] is True
    base = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": body["model"]}
    chunks = [
        {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Cut it."}}]},
        {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    if (body.get("stream_options") or {}).get("include_usage"):
        usage = {"prompt_tokens": 1200, "completion_tokens": 34, "total_tokens": 1234}
        chunks.append({**base, "choices": [], "usage": usage})
    sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=sse.encode(), headers={"content-type": "text/event-stream"})


async def test_a_streamed_editor_call_reports_its_real_tokens_and_cost() -> None:
    settings = Settings(
        database_url_api="postgresql://app_api@localhost/avc",
        jwt_secret=SecretStr("x" * 16),
        openai_api_key=SecretStr("sk-test"),
        openai_chat_model="gpt-test",
    )
    model = chat_model(settings, "agent", transport=httpx.MockTransport(_openai_stream))
    recorded: list[tuple[str, int, float]] = []

    async def record(name: str, tokens: int, cost: float) -> None:
        recorded.append((name, tokens, cost))

    spent = {"usd": 0.0, "tokens": 0.0}
    final = [""]
    with patch("app.agent.run.events.publish_chat", _ignore_publish):
        async for event in model.astream_events([("user", "Trim the intro.")], version="v2"):
            await publish_stream_event(
                dict(event),
                chat_id=uuid4(),
                turn_id=uuid4(),
                spent=spent,
                usd_per_million=5.0,
                model_name="gpt-test",
                record=record,
                save=_unused_save,
                phase=_unused_phase,
                final_box=final,
            )
    assert recorded == [("gpt-test", 1234, 1234 / 1_000_000 * 5.0)]
    assert spent["tokens"] == 1234 and spent["usd"] > 0
    assert final == ["Cut it."]


async def _ignore_publish(_chat_id: object, _event: object) -> None:
    return None


async def test_a_closed_turn_saves_its_cost_and_tokens(client: httpx.AsyncClient) -> None:
    headers = await _user(client)
    video = (await client.post("/videos", json={"title": "Cost"}, headers=headers)).json()["video_id"]
    chat = (await client.post(f"/videos/{video}/chats", headers=headers)).json()["chat_id"]
    sent = await client.post(f"/chats/{chat}/messages", json={"text": "Trim."}, headers=headers)
    assert sent.status_code == 202, sent.text
    turn = sent.json()["turn_id"]
    workspace = (await client.get("/me", headers=headers)).json()["workspaces"][0]["id"]
    settings = get_settings()
    assert settings.database_url_worker
    await db.open_worker_pool(settings.database_url_worker)
    try:
        await _close(
            UUID(workspace),
            UUID(video),
            UUID(chat),
            UUID(turn),
            "chat",
            "complete",
            "Trimmed.",
            duration_ms=900,
            tokens=1234,
            cost_usd=0.00617,
        )
        async with db.worker_tx(UUID(workspace)) as conn:
            row = await (
                await conn.execute("select status, cost_usd from agent_turns where id = %s", (turn,))
            ).fetchone()
    finally:
        await db.close_worker_pool()
    assert row is not None and row["status"] == "complete" and float(row["cost_usd"]) == 0.00617
    saved = (await client.get(f"/chats/{chat}/events", headers=headers)).json()
    result = [e["data"] for e in saved if e["type"] == "result"]
    assert result == [{"status": "complete", "duration_ms": 900, "cost_usd": 0.00617, "tokens": 1234}]
