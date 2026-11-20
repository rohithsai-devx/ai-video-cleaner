import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import harness.run as run
import httpx
import pytest
from harness.store import LocalStore
from harness.usage import UsageTransport
from metrics.cost import SPEECH_BUDGET_USD, ProviderCall, price_calls, provider_calls, speech_usd

from app.shared.storage.gcs import GcsStorage


def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    renders = tmp_path / "renders"
    monkeypatch.setattr(run, "_RENDERS", renders)
    monkeypatch.setattr(run, "_STORE", tmp_path / "store")
    monkeypatch.setattr(run, "_CACHE", tmp_path / "cache")
    return renders


@pytest.mark.asyncio
async def test_preprocess_failure_clears_stale_outputs_and_writes_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    renders = _isolate(monkeypatch, tmp_path)
    case = renders / "case-a"
    case.mkdir(parents=True)
    (case / "out.mp4").write_bytes(b"stale")
    (case / "result.json").write_text('{"stale": true}', encoding="utf-8")

    closed: list[str] = []

    class Closer:
        def __init__(self, name: str) -> None:
            self.name = name

        def close(self) -> None:
            closed.append(self.name)

    def fake_providers(*_args: Any) -> tuple[Any, Any, list[Any]]:
        return object(), object(), [Closer("a"), Closer("b")]

    async def failing_preprocess(*_args: Any) -> Any:
        raise RuntimeError("ffmpeg exploded")

    monkeypatch.setattr(run, "_providers", fake_providers)
    monkeypatch.setattr(run, "_preprocess", failing_preprocess)
    with pytest.raises(RuntimeError):
        await run.run_case("case-a", tmp_path / "clip.mp4")

    assert not (case / "out.mp4").exists()
    body = json.loads((case / "result.json").read_text(encoding="utf-8"))
    assert body["error"] == "RuntimeError: ffmpeg exploded"
    assert body["state"] is None
    assert closed == ["a", "b"]


def test_cache_root_is_per_case() -> None:
    assert run._cache_root("case-a", "abc") != run._cache_root("case-b", "abc")
    assert run._cache_root("case-a", "abc").is_relative_to(run._CACHE)


@pytest.mark.asyncio
async def test_render_fps_probes_the_mezzanine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "store")
    run_id = uuid4()
    store.put_bytes(store.mezz_uri(run_id), b"mezz", "video/mp4")
    seen: list[Path] = []

    class Probe:
        fps = 29.97

    async def fake_probe(path: Path) -> Probe:
        seen.append(Path(path))
        return Probe()

    monkeypatch.setattr(run.media, "probe", fake_probe)
    assert await run._render_fps(store, run_id) == 29.97
    assert seen == [tmp_path / "store" / "runs" / str(run_id) / "pre" / "mezz.mp4"]


def test_state_json_does_not_swallow_unexpected_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_raw: Any) -> Any:
        raise RuntimeError("bug")

    monkeypatch.setattr(run.AgentState, "model_validate", boom)
    with pytest.raises(RuntimeError):
        run._state_json({})


def test_local_store_is_gcs_storage_and_inherits_layout(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "store")
    assert isinstance(store, GcsStorage)
    assert "mezz_uri" not in LocalStore.__dict__
    assert "poster_uri" not in LocalStore.__dict__
    assert store.mezz_uri("r1") == "gs://eval-local/runs/r1/pre/mezz.mp4"
    assert store.local_path("gs://eval-local/a/b.bin") == tmp_path / "store" / "a" / "b.bin"
    with pytest.raises(ValueError):
        store.local_path("gs://eval-local/../escape")


@pytest.mark.asyncio
async def test_local_store_copy_and_missing_download(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "store")
    await store.put("gs://eval-local/a.bin", b"x", "application/octet-stream")
    await store.copy("gs://eval-local/a.bin", "gs://eval-local/b/c.bin")
    assert store.download_bytes("gs://eval-local/b/c.bin") == b"x"
    with pytest.raises(FileNotFoundError):
        await store.download_to("gs://eval-local/missing", tmp_path / "out.bin")


def _transport(body: bytes, content_type: str = "application/json") -> httpx.MockTransport:
    headers = {"content-type": content_type}
    return httpx.MockTransport(lambda _request: httpx.Response(200, content=body, headers=headers))


def test_usage_records_response_model() -> None:
    usage: list[dict[str, Any]] = []
    body = json.dumps({"model": "gpt-6-luna-2026", "usage": {"input_tokens": 1000, "output_tokens": 10}})
    with httpx.Client(transport=UsageTransport(_transport(body.encode()), usage)) as client:
        client.post("https://api.test/v1/responses", json={"model": "gpt-6-luna"})
    assert usage == [{"model": "gpt-6-luna-2026", "usage": {"input_tokens": 1000, "output_tokens": 10}}]


def test_usage_falls_back_to_request_model() -> None:
    usage: list[dict[str, Any]] = []
    body = json.dumps({"text": "hi", "usage": {"type": "duration", "seconds": 60}})
    with httpx.Client(transport=UsageTransport(_transport(body.encode()), usage)) as client:
        client.post(
            "https://api.test/v1/audio/transcriptions", data={"model": "whisper-1"}, files={"file": b"x"}
        )
        client.post("https://api.test/v1/x", json={"model": "gpt-6-sol"})
    assert [row["model"] for row in usage] == ["whisper-1", "gpt-6-sol"]


def test_usage_rows_price_through_provider_calls() -> None:
    rows = [
        {"model": "gpt-6-sol", "usage": {"input_tokens": 1_000_000, "output_tokens": 0}},
        {"model": "whisper-1", "usage": {"type": "duration", "seconds": 60}},
    ]
    calls = provider_calls(rows)
    assert calls[0] == ProviderCall(model="gpt-6-sol", usage={"input_tokens": 1_000_000, "output_tokens": 0})
    assert price_calls(calls).usd == pytest.approx(2.006)


def test_speech_budget_until_tts_usage_is_seen() -> None:
    assert SPEECH_BUDGET_USD == 0.05
    assert speech_usd(price_calls([]), voiced=True) == 0.05
    assert speech_usd(price_calls([]), voiced=False) == 0.0
    measured = price_calls([ProviderCall(model="gpt-4o-mini-tts", usage={"output_tokens": 1000})])
    assert speech_usd(measured, voiced=True) == pytest.approx(0.012)


@pytest.mark.asyncio
async def test_run_case_clears_prior_run_objects_but_keeps_pre(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _isolate(monkeypatch, tmp_path)
    run_id = run._ref("case-a", "").id
    other_id = run._ref("case-b", "").id
    store = tmp_path / "store"
    stale = [
        store / "runs" / str(run_id) / "voice" / "abc.wav",
        store / "runs" / str(run_id) / "post" / "v1" / "final.mp4",
    ]
    kept = [
        store / "runs" / str(run_id) / "pre" / "mezz.mp4",
        store / "runs" / str(other_id) / "voice" / "abc.wav",
    ]
    for path in stale + kept:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    seen: list[bool] = []

    def fake_providers(*_args: Any) -> tuple[Any, Any, list[Any]]:
        return object(), object(), []

    async def failing_preprocess(*_args: Any) -> Any:
        seen.extend(path.exists() for path in stale)
        raise RuntimeError("stop")

    monkeypatch.setattr(run, "_providers", fake_providers)
    monkeypatch.setattr(run, "_preprocess", failing_preprocess)
    with pytest.raises(RuntimeError):
        await run.run_case("case-a", tmp_path / "clip.mp4")

    assert seen == [False, False]
    assert all(path.exists() for path in kept)


def test_providers_closes_made_transports_when_reviewer_build_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    closed: list[int] = []

    class FakeTransport:
        def __init__(self, *_args: Any) -> None:
            self.n = len(made)
            made.append(self)

        def close(self) -> None:
            closed.append(self.n)

    made: list[FakeTransport] = []
    calls: list[int] = []

    def fake_build(*_args: Any, **_kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("bad reviewer model")
        return object()

    monkeypatch.setattr(run, "UsageTransport", FakeTransport)
    monkeypatch.setattr(run, "build", fake_build)
    with pytest.raises(RuntimeError):
        run._providers(run.get_settings(), LocalStore(tmp_path / "store"), [], [])
    assert closed == [0, 1]
