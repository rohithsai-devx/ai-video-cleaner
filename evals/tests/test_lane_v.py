"""Lane V: eval honesty. Outcome from the agent's own accept rule, the loudness band, the cache key."""

import json
from pathlib import Path
from typing import Any

import harness.run as run
import pytest
import run_eval
from metrics.gates import CaseInput, _loudness_ok
from metrics.report import build_report

from app.contracts.pipeline import AgentState, PreprocessResult


def _state(stage: str, flags: list[str]) -> dict[str, Any]:
    pre = PreprocessResult(
        mezz_uri="gs://b/m.mp4",
        audio_uri="gs://b/a.wav",
        duration=150.0,
        fps=30.0,
        width=1280,
        height=720,
        words=[],
        keyframes=[],
        segments=[],
    )
    state = AgentState(run_id="r", mode="review", voice="ai", voice_wps=2.5, pre=pre)
    body = state.model_dump(mode="json")
    body["stage"] = stage
    body["flags"] = flags
    return body


_CASE = {"id": "c-1-0", "source": {"start_s": 0, "end_s": 150}, "voice": "ai"}


def test_v1_baseline_result_with_max_attempts_and_no_accepted_key_is_sent_to_review(tmp_path: Path) -> None:
    result = {"state": _state("done", ["max_attempts"]), "units": [], "usage": []}
    assert "accepted" not in result
    case = run_eval.case_input(_CASE, result, tmp_path / "out.mp4")
    assert case.accepted is False
    record = build_report([case])["cases"][0]
    assert record["outcome"] == "sent_to_review"


def test_done_without_cap_flags_is_auto_rendered(tmp_path: Path) -> None:
    for flags, expected in (([], True), (["spot_generation_failed"], False), (["other"], True)):
        case = run_eval.case_input(_CASE, {"state": _state("done", flags)}, tmp_path / "out.mp4")
        assert case.accepted is expected
    unfinished = run_eval.case_input(_CASE, {"state": _state("edit", [])}, tmp_path / "out.mp4")
    assert unfinished.accepted is False
    assert run_eval.case_input(_CASE, {"state": None}, tmp_path / "out.mp4").accepted is False


def test_report_gives_review_rate_and_pass_rates_over_auto_rendered_and_all() -> None:
    cases = [
        CaseInput(case_id="a", clip_s=10.0, accepted=True),
        CaseInput(case_id="b", clip_s=10.0, accepted=False),
        CaseInput(case_id="c", clip_s=10.0, accepted=False),
        CaseInput(case_id="d", clip_s=10.0, accepted=False),
    ]
    body = build_report(cases)
    assert [record["outcome"] for record in body["cases"]] == [
        "auto_rendered",
        "sent_to_review",
        "sent_to_review",
        "sent_to_review",
    ]
    aggregate = body["aggregate"]
    assert aggregate["review_rate"] == pytest.approx(0.75)
    assert aggregate["auto_rendered"] == 1
    guards = {"delivery", "freeze", "dead_air", "loudness", "repeated_phrase"}
    assert set(aggregate["pass_rate_auto_rendered"]) == guards
    assert aggregate["pass_rate_auto_rendered"]["delivery"] == 0.0
    assert aggregate["pass_rate"]["delivery"] == 0.0


def test_auto_rendered_rates_are_blank_when_nothing_was_auto_rendered() -> None:
    body = build_report([CaseInput(case_id="a", clip_s=10.0)])
    assert body["aggregate"]["review_rate"] == 1.0
    assert body["aggregate"]["pass_rate_auto_rendered"]["delivery"] is None


def test_v2_loudness_band_is_minus_18_to_minus_14() -> None:
    assert _loudness_ok(-16.0, -2.0)
    assert not _loudness_ok(-20.0, -2.0)
    assert not _loudness_ok(-13.0, -2.0)
    assert not _loudness_ok(-16.0, -0.5)
    assert _loudness_ok(-18.0, -1.0)


def test_v3_changing_a_fingerprinted_file_changes_the_cache_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files = [tmp_path / name for name in ("media.py", "segment.py", "vlm_context.py")]
    for path in files:
        path.write_text("x = 1\n")
    monkeypatch.setattr(run, "_FINGERPRINT", tuple(files))
    before = run._cache_key("clipdigest")
    assert run._cache_key("clipdigest") == before
    files[2].write_text("x = 2\n")
    assert run._cache_key("clipdigest") != before
    assert run._cache_key("other") != run._cache_key("clipdigest")


def test_fingerprint_names_the_preprocess_sources() -> None:
    names = {(path.parent.name, path.name) for path in run._FINGERPRINT}
    assert names == {("pipeline", "media.py"), ("pipeline", "segment.py"), ("nodes", "vlm_context.py")}
    assert all(path.is_file() for path in run._FINGERPRINT)


def test_clear_cache_drops_only_that_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(run, "_CACHE", tmp_path / "cache")
    for case_id in ("a", "b"):
        (tmp_path / "cache" / case_id / "k").mkdir(parents=True)
    run._clear_cache("a")
    assert not (tmp_path / "cache" / "a").exists()
    assert (tmp_path / "cache" / "b").is_dir()


def test_fresh_flag_reaches_the_runner(tmp_path: Path) -> None:
    evals = tmp_path / "evals"
    (evals / "cases" / "c-1-0").mkdir(parents=True)
    (evals / "manifest.yaml").write_text(json.dumps({"cases": ["c-1-0"]}))
    (evals / "cases" / "c-1-0" / "case.yaml").write_text(json.dumps(_CASE))
    seen: list[dict[str, Any]] = []

    async def fake(_case_id: str, _clip: Path, **kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs)
        return {}

    out = tmp_path / "reports" / "r.json"
    run_eval.main(["--fresh", "--out", str(out)], evals_root=evals, renders_root=tmp_path / "r", runner=fake)
    run_eval.main(["--out", str(out)], evals_root=evals, renders_root=tmp_path / "r", runner=fake)
    assert seen[0]["fresh"] is True
    assert "fresh" not in seen[1]
