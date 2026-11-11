"""Provider traces use their own app_worker transaction; scripted HTTP never contacts a model."""

import asyncio
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.auth.security import decode_token
from app.providers import Call, ProviderError, build
from app.providers.recorder import recorder
from app.runs import lifecycle
from app.shared.db import tenant_tx
from tests.factories import _user, worker_tx
from tests.providers.test_bundle import Label, _chat, _settings, _transport


async def _call(client: httpx.AsyncClient) -> Call:
    user = await _user(client)
    user_id = decode_token(user["Authorization"].removeprefix("Bearer "))
    video_id = uuid4()
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute("select workspace_id from workspace_members where user_id = %s", (user_id,))
        workspace = await cur.fetchone()
        assert workspace is not None
        workspace_id = workspace["workspace_id"]
        await conn.execute(
            "insert into videos (id, workspace_id, owner_id, raw_uri, status)"
            " values (%s, %s, %s, %s, 'uploaded')",
            (video_id, workspace_id, user_id, f"gs://test/{video_id}.webm"),
        )
        run, _ = await lifecycle.start(
            conn, video_id=video_id, mode="review", voice="original", voice_id=None
        )
    return Call(workspace_id=str(workspace_id), run_id=str(run.id), stage="script_writer")


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("status,ok", [(200, True), (500, False)])
async def test_complete_writes_one_provider_call_in_its_own_transaction(
    client: httpx.AsyncClient, status: int, ok: bool
) -> None:
    call = await _call(client)
    transport, seen = _transport(status, _chat({"label": "keep"}) if ok else b"")
    providers = build(_settings(), transport=transport, recorder=recorder())
    if ok:
        # A synchronous provider call made on the event loop must still persist its trace.
        assert providers.complete(call, [], Label) == Label(label="keep")
    else:
        with pytest.raises(ProviderError):
            await asyncio.to_thread(providers.complete, call, [], Label)
    assert len(seen) == 1

    # The call finished before this separate worker transaction starts; the row must be committed.
    async with worker_tx(call.workspace_id) as conn:
        rows = await (
            await conn.execute(
                "select stage, provider, model, run_id, ok, latency_ms, units, cost_usd, error"
                " from provider_calls where run_id = %s",
                (call.run_id,),
            )
        ).fetchall()
    assert len(rows) == 1
    stage, provider, model, run_id, stored_ok, latency_ms, units, cost_usd, error = rows[0]
    assert (stage, provider, model, str(run_id), stored_ok) == (
        "script_writer",
        "openai",
        "gpt-6-luna",
        call.run_id,
        ok,
    )
    assert latency_ms >= 0
    assert units is None and cost_usd is None
    assert error is None if ok else "provider returned 500" in error


@pytest.mark.asyncio(loop_scope="session")
async def test_failed_insert_is_logged_and_does_not_fail_complete(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # This valid UUID has no matching workspace, so the insert fails the workspace FK.
    invalid = Call(
        workspace_id="00000000-0000-0000-0000-000000000000", run_id=str(uuid4()), stage="script_writer"
    )
    transport, seen = _transport(200, _chat({"label": "keep"}))
    providers = build(_settings(), transport=transport, recorder=recorder())
    assert await asyncio.to_thread(providers.complete, invalid, [], Label) == Label(label="keep")
    assert len(seen) == 1
    assert "could not record provider call" in caplog.text


def test_injected_failing_recorder_does_not_fail_complete(caplog: pytest.LogCaptureFixture) -> None:
    def fail(_row: Any) -> None:
        raise RuntimeError("recording unavailable")

    transport, seen = _transport(200, _chat({"label": "keep"}))
    assert build(_settings(), transport=transport, recorder=fail).complete(
        Call(workspace_id="ws", run_id="run", stage="script_writer"), [], Label
    ) == Label(label="keep")
    assert len(seen) == 1
    assert "recording unavailable" in caplog.text
