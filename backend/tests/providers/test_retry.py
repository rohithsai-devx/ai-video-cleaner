"""Transport retries survive a one-minute outage (R4); provider errors keep their detail in logs (R5)."""

import logging

import httpx
import pytest

from app.agent.agent import _retryable  # pyright: ignore[reportPrivateUsage]
from app.agent.revise import call_with_repair
from app.providers import retry
from app.providers.errors import InvalidResponse, NodeRetriesExhausted, ProviderError, TransportError
from app.providers.http import BODY_CHARS, post


class _Clock:
    """A fake clock that only moves when the policy sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.waits: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds

    def policy(self, **kw: float) -> retry.Backoff:
        return retry.Backoff(sleep=self.sleep, clock=lambda: self.now, jitter=lambda: 0.5, **kw)  # type: ignore[arg-type]


def _down_for(clock: _Clock, seconds: float, error: Exception | None = None):  # noqa: ANN202
    calls = {"n": 0}

    def call() -> str:
        calls["n"] += 1
        if clock.now < seconds:
            raise error or TransportError("provider returned 503")
        return "ok"

    return call, calls


@pytest.mark.parametrize("outage", [5.0, 30.0, 59.0])
def test_an_outage_shorter_than_the_budget_is_waited_out(outage: float) -> None:
    clock = _Clock()
    call, _ = _down_for(clock, outage)
    assert clock.policy().run(call) == "ok"
    assert clock.now <= retry.BUDGET_S + 1e-9
    assert all(0 < w <= retry.MAX_WAIT_S for w in clock.waits)
    assert clock.waits[:-1] == sorted(clock.waits[:-1])  # exponential, then capped; the last may be clamped


def test_an_outage_past_the_budget_raises_the_transport_error() -> None:
    clock = _Clock()
    call, calls = _down_for(clock, 1_000.0)
    with pytest.raises(TransportError, match="503"):
        clock.policy().run(call)
    assert clock.now == pytest.approx(retry.BUDGET_S)  # the last wait is clamped to the budget's end
    assert calls["n"] >= retry.MIN_CALLS


def test_retry_after_sets_the_wait() -> None:
    clock = _Clock()
    call, _ = _down_for(clock, 1.0, TransportError("provider returned 429", retry_after=7.0))
    assert clock.policy().run(call) == "ok"
    assert clock.waits == [7.0]


@pytest.mark.parametrize("error", [InvalidResponse("bad json"), ProviderError("no words", retryable=True)])
def test_only_transport_errors_sleep(error: ProviderError) -> None:
    clock = _Clock()
    call, calls = _down_for(clock, 1.0, error)
    with pytest.raises(type(error)):
        clock.policy().run(call)
    assert (calls["n"], clock.waits) == (1, [])


def test_call_with_repair_waits_out_an_outage_in_one_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(retry, "DEFAULT", clock.policy())
    seen: list[InvalidResponse | None] = []

    def operation(repair: InvalidResponse | None) -> str:
        seen.append(repair)
        if clock.now < 40.0:
            raise TransportError("provider timed out (ReadTimeout)")
        return "draft"

    assert call_with_repair("script_writer", operation, 3) == "draft"
    assert set(seen) == {None}


def test_call_with_repair_ends_the_node_once_the_budget_is_spent(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(retry, "DEFAULT", clock.policy())

    def operation(_repair: InvalidResponse | None) -> str:
        raise TransportError("provider returned 502")

    with pytest.raises(NodeRetriesExhausted) as raised:
        call_with_repair("script_writer", operation, 3)
    assert isinstance(raised.value.last_error, TransportError) and raised.value.retryable
    assert clock.now == pytest.approx(retry.BUDGET_S)  # one budget, not one per attempt
    assert not _retryable(raised.value) and not _retryable(TransportError("x"))


def test_call_with_repair_repairs_without_sleeping(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(retry, "DEFAULT", clock.policy())
    seen: list[InvalidResponse | None] = []

    def operation(repair: InvalidResponse | None) -> str:
        seen.append(repair)
        if repair is None:
            raise InvalidResponse("missing blocks", "{}")
        return "fixed"

    assert call_with_repair("script_writer", operation, 3) == "fixed"
    assert seen[0] is None and isinstance(seen[1], InvalidResponse) and clock.waits == []


# ---------- R5: http.post logs detail, never the request ----------


def _client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(transport=handler, headers={"Authorization": "Bearer sk-secret-key"})


def test_a_5xx_logs_its_status_and_truncated_body_and_carries_retry_after(
    caplog: pytest.LogCaptureFixture,
) -> None:
    body = "upstream overloaded " + "x" * 2_000
    client = _client(
        httpx.MockTransport(lambda _r: httpx.Response(503, text=body, headers={"Retry-After": "4"}))
    )
    with caplog.at_level(logging.WARNING), pytest.raises(TransportError) as raised:
        post(
            client, "https://api.example.com/v1/chat?key=sk-query-key", json={"prompt": "private prompt text"}
        )
    assert str(raised.value) == "provider returned 503" and raised.value.retry_after == 4.0
    text = caplog.text
    assert "503" in text and "upstream overloaded" in text and "api.example.com" in text
    logged = next(r.getMessage() for r in caplog.records if "503" in r.getMessage())
    assert len(logged) < BODY_CHARS + 100
    for secret in ("private prompt text", "sk-secret-key", "sk-query-key"):
        assert secret not in text


def test_a_4xx_is_terminal_and_logs_its_body(caplog: pytest.LogCaptureFixture) -> None:
    client = _client(
        httpx.MockTransport(lambda _r: httpx.Response(400, json={"error": {"code": "empty_string"}}))
    )
    with caplog.at_level(logging.WARNING), pytest.raises(ProviderError) as raised:
        post(client, "https://api.example.com/v1/audio/speech", json={"input": ""})
    assert not raised.value.retryable and not isinstance(raised.value, TransportError)
    assert "empty_string" in caplog.text


def test_a_connection_error_keeps_its_type(caplog: pytest.LogCaptureFixture) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with caplog.at_level(logging.WARNING), pytest.raises(TransportError) as raised:
        post(_client(httpx.MockTransport(refuse)), "https://api.example.com/v1/chat", json={"prompt": "p"})
    assert "ConnectError" in str(raised.value) and "ConnectError" in caplog.text
