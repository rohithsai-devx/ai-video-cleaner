import ast
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest
from metrics import gates as gates_module
from metrics import quality as quality_module
from metrics import report as report_module
from metrics.cost import ProviderCall, price_calls
from metrics.gates import (
    CaseInput,
    MissingToolError,
    dead_air_gate,
    evaluate,
    freeze_gate,
    loudness_gate,
    must_go_gate,
    must_keep_gate,
    must_say_gate,
    repeated_phrase_gate,
)
from metrics.quality import Judge, QualityInput
from metrics.report import write_report

from app.contracts.pipeline import (
    CheckResult,
    EditPlan,
    EDLEntry,
    Script,
    ScriptBlock,
    SegContext,
    Word,
)
from app.runs.checks import plays
from app.runs.timeline import Piece, Unit


def test_freeze_over_one_second_fails_and_one_second_passes() -> None:
    over = freeze_gate([Unit(pieces=[Piece(src=(0.0, 2.0), freeze_s=1.5)], audio="silence")])
    at_limit = freeze_gate([Unit(pieces=[Piece(src=(0.0, 2.0), freeze_s=1.0)], audio="silence")])
    split = freeze_gate(
        [
            Unit(
                pieces=[Piece(src=(0.0, 1.0), freeze_s=0.6), Piece(src=(1.0, 2.0), freeze_s=0.6)],
                audio="silence",
            )
        ]
    )
    assert over.passed is False
    assert over.detail["longest_freeze_s"] == 1.5
    assert at_limit.passed is True
    # The gate is the unit's summed hold, the same number holds.long_holds uses.
    assert split.passed is False
    assert split.detail["longest_freeze_s"] == pytest.approx(1.2)


def test_must_go_that_plays_fails_and_a_short_keep_fails_and_empty_lists_pass() -> None:
    units = [Unit(pieces=[Piece(src=(0.0, 2.0))], audio="silence")]
    assert must_go_gate(units, [(0.0, 1.0)], 30.0).passed is False
    # 0.1s of a 2s span is under min(0.5s, half the span).
    short = must_keep_gate(units, [(1.9, 3.9)], 30.0)
    assert short.passed is False
    assert short.detail["short"][0]["overlap_s"] == pytest.approx(0.1)
    assert must_go_gate(units, [], 30.0).passed is True
    assert must_keep_gate(units, [], 30.0).passed is True


def test_later_gates_still_run_when_delivery_fails() -> None:
    verdict = evaluate(
        CaseInput(
            case_id="short",
            clip_s=10.0,
            units=[Unit(pieces=[Piece(src=(0.0, 2.0), freeze_s=1.5)], audio="silence")],
            output=None,
            must_go=[(0.0, 1.0)],
            must_keep=[(10.0, 12.0)],
            must_say=["export"],
            script=_script(("b1", "nothing here")),
            checks=[CheckResult(name="hold_bounded", passed=False, target="script_writer")],
        )
    )
    assert [gate.name for gate in verdict.gates] == [
        "delivery",
        "freeze",
        "dead_air",
        "loudness",
        "repeated_phrase",
        "must_go",
        "must_keep",
        "must_say",
    ]
    assert verdict.passed is False
    assert verdict.first_failed == "delivery"
    assert verdict.would_block is True
    passed = {gate.name: gate.passed for gate in verdict.gates}
    # must_keep fails here, so the cut-reading gates are n/a (None), not failures. Freeze still reports.
    assert passed["freeze"] is not None
    assert passed["dead_air"] is False
    assert passed["loudness"] is False
    assert passed["must_go"] is None
    assert passed["must_keep"] is False
    assert passed["must_say"] is False
    assert passed["repeated_phrase"] is None


def test_repeated_phrase_catches_a_shared_line_and_skips_original_voice() -> None:
    phrase = "one two three four five"
    shared = [f"{phrase} extra", f"lead {phrase}"]
    assert repeated_phrase_gate(shared, "ai").passed is False
    assert repeated_phrase_gate([f"{phrase} {phrase}"], "ai").passed is False
    assert repeated_phrase_gate(shared, "original").passed is True


def test_original_must_say_uses_words_whose_midpoint_is_in_a_playing_span() -> None:
    units = [Unit(pieces=[Piece(src=(0.0, 2.0))], audio="source")]
    words = [Word(w="export", start=0.4, end=0.8), Word(w="later", start=4.0, end=4.2)]
    assert must_say_gate(["export"], "original", [], words, units).passed is True
    assert must_say_gate(["later"], "original", [], words, units).passed is False
    # Original voice matches case-insensitively, like the AI branch.
    assert must_say_gate(["EXPORT"], "original", [], words, units).passed is True
    assert must_say_gate(["Export"], "ai", ["please Export the file"], [], units).passed is True


def test_silent_audio_fails_dead_air_and_loudness_and_a_tone_passes_dead_air(tmp_path: Path) -> None:
    silent = tmp_path / "silent.mp4"
    tone = tmp_path / "tone.mp4"
    _write_mp4(silent, 6.0, silent=True)
    _write_mp4(tone, 1.0, silent=False)
    air = dead_air_gate(silent)
    loud = loudness_gate(silent)
    tone_air = dead_air_gate(tone)
    assert air.passed is False
    assert air.detail["longest_silence_s"] > 5
    assert loud.passed is False
    assert tone_air.passed is True
    assert tone_air.detail["longest_silence_s"] <= 5


def test_zero_quality_scores_do_not_fail_a_passing_case(tmp_path: Path) -> None:
    media = tmp_path / "ok.mp4"
    _write_mp4(media, 6.0, silent=False)
    dest = tmp_path / "report.json"
    case = _audible_case("ok", media)
    write_report([case], dest, judge=lambda _item: (0.0, 0.0, 0.0))
    saved = json.loads(dest.read_text(encoding="utf-8"))
    record = saved["cases"][0]
    assert record["passed"] is True
    assert record["first_failed"] is None
    assert record["quality"] == {"picture": 0.0, "natural": 0.0, "invented": 0.0}
    assert saved["aggregate"]["quality"] == {"picture": 0.0, "natural": 0.0, "invented": 0.0}
    # A static picture trips freezedetect. That number is not the freeze gate.
    assert record["freezedetect_s"] > 1
    assert record["longest_freeze_s"] == 0
    assert dest.with_suffix(".md").is_file()


def test_deepeval_import_stays_inside_the_scoring_function() -> None:
    path = Path(__file__).resolve().parents[1] / "metrics" / "quality.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    assert not any(_imports_deepeval(node) for node in tree.body)
    scorer = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_score_with_geval"
    )
    assert any(_imports_deepeval(child) for child in ast.walk(scorer))


def test_quality_mean_skips_delivery_failures_and_keeps_guard_failures(tmp_path: Path) -> None:
    media = tmp_path / "ok.mp4"
    _write_mp4(media, 6.0, silent=False)
    missing = CaseInput(
        case_id="missing",
        clip_s=6.0,
        output=None,
        script=_script(("b1", "The export finishes cleanly.")),
    )

    def judge(item: QualityInput) -> tuple[float, float, float]:
        return {"ok": (0.0, 0.0, 0.0), "frozen": (0.5, 0.5, 0.5), "missing": (1.0, 1.0, 1.0)}[item.case_id]

    saved = json.loads(
        _written(
            tmp_path / "means.json",
            [_audible_case("ok", media), _audible_case("frozen", media, freeze_s=1.5), missing],
            judge,
        ).read_text(encoding="utf-8")
    )
    by_id = {record["id"]: record for record in saved["cases"]}
    assert by_id["ok"]["passed"] is True
    assert by_id["frozen"]["passed"] is False
    assert by_id["frozen"]["first_failed"] == "freeze"
    assert by_id["missing"]["quality"] == {"picture": 1.0, "natural": 1.0, "invented": 1.0}
    assert saved["aggregate"]["quality"]["picture"] == pytest.approx(0.25)


def test_usage_is_priced_from_the_table_and_gemma_stays_blank() -> None:
    priced = price_calls(
        [
            ProviderCall("gpt-6-luna", usage={"prompt_tokens": 1_000_000, "completion_tokens": 2_000_000}),
            ProviderCall("gpt-6-sol", usage={"input_tokens": 500_000, "output_tokens": 100_000}),
            ProviderCall("whisper-1", usage={"seconds": 120}),
            ProviderCall(
                "gpt-4o-mini-tts-2025-12-15",
                usage={"input_tokens": 1_000_000, "output_tokens": 1_000_000},
            ),
            ProviderCall("gemma-4", provider="gemma", usage={"prompt_tokens": 9_000_000}),
            ProviderCall("gpt-6-luna", usage=None),
        ]
    )
    # luna 1.10 + sol 2 + whisper 0.012 + tts 12.60. The extra luna call has no usage.
    assert priced.usd == pytest.approx(15.712)
    assert priced.calls_by_model["gpt-6-luna"] == 2
    assert priced.usd_by_model["gpt-6-luna"] == pytest.approx(1.1)
    assert priced.calls_by_model["gemma-4"] == 1
    assert priced.usd_by_model["gemma-4"] is None
    assert priced.has_gemma is True


def test_baseline_deltas_are_printed_and_the_baseline_file_is_kept(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    media = tmp_path / "ok.mp4"
    _write_mp4(media, 6.0, silent=False)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "aggregate": {
                    "pass_rate": {"delivery": 1.0},
                    "quality": {"picture": 1.0, "natural": 1.0, "invented": 1.0},
                    "usd": 1.0,
                }
            }
        ),
        encoding="utf-8",
    )
    before = baseline.read_bytes()
    dest = tmp_path / "run.json"
    body = write_report([_audible_case("ok", media)], dest, judge=lambda _item: (0.0, 0.0, 0.0))
    assert baseline.read_bytes() == before
    assert body["deltas"]["quality.picture"]["delta"] == pytest.approx(-1.0)
    assert "baseline deltas" in capsys.readouterr().out
    with pytest.raises(ValueError, match="baseline.json"):
        write_report([], baseline, judge=lambda _item: (0.0, 0.0, 0.0))
    assert baseline.read_bytes() == before


def test_failed_must_keep_still_reports_a_freeze(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = gates_module._Probe(has_video=True, has_audio=True, duration_s=10.0, error=None)
    clean = gates_module._Measured(
        probe=probe,
        longest_silence_s=0.0,
        integrated_lufs=-16.0,
        true_peak_dbtp=-2.0,
        freezedetect_s=0.0,
        error=None,
    )
    monkeypatch.setattr(gates_module, "measure_output", lambda _path: clean)
    held = [Unit(pieces=[Piece(src=(0.0, 2.0), freeze_s=1.5)], audio="clip", block_id="b1")]
    keep_missed = evaluate(CaseInput(case_id="c", clip_s=10.0, units=held, must_keep=[(5.0, 9.0)]))
    statuses = {gate.name: gate.status for gate in keep_missed.gates}
    assert statuses["freeze"] == "fail"
    assert statuses["must_keep"] == "fail"
    assert keep_missed.passed is False
    assert keep_missed.first_failed == "freeze"
    freeze_only = evaluate(CaseInput(case_id="c", clip_s=10.0, units=held))
    assert {gate.name: gate.status for gate in freeze_only.gates}["freeze"] == "fail"
    assert freeze_only.first_failed == "freeze"


def _audible_case(case_id: str, media: Path, *, freeze_s: float = 0.0) -> CaseInput:
    return CaseInput(
        case_id=case_id,
        clip_s=6.0,
        output=media,
        units=[Unit(pieces=[Piece(src=(0.0, 2.0), freeze_s=freeze_s)], audio="clip", block_id="b1")],
        script=_script(("b1", "The export finishes cleanly.")),
        plan=EditPlan(
            entries=[EDLEntry(seg_id="s1", src=(0.0, 2.0), action="keep", block_id="b1", reasoning="keep")]
        ),
        seg_contexts=[_context("s1")],
        clip_seconds={"b1": 3.0},
        notes="Keep the export.",
        transcript="export finishes",
    )


def _script(*blocks: tuple[str, str]) -> Script:
    return Script(
        blocks=[
            ScriptBlock(
                block_id=block_id,
                text=text,
                seg_ids=["s1"],
                source_span=(0.0, 2.0),
                target_min=0.0,
                target_max=4.0,
                est_dur=1.0,
            )
            for block_id, text in blocks
        ]
    )


def _context(seg_id: str) -> SegContext:
    return SegContext(
        seg_id=seg_id,
        label="export",
        reasoning="export",
        cuttable=False,
        min_dur=0.0,
        max_dur=2.5,
        max_speed=1.0,
        by="vlm",
    )


def test_missing_ffmpeg_raises_a_setup_error_instead_of_failing_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    media = tmp_path / "any.mp4"
    media.write_bytes(b"not a video")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(MissingToolError, match="ffprobe"):
        evaluate(CaseInput(case_id="x", clip_s=6.0, output=media))


def test_judge_errors_become_missing_scores_and_the_report_still_writes(tmp_path: Path) -> None:
    media = tmp_path / "ok.mp4"
    _write_mp4(media, 6.0, silent=False)

    def judge(item: QualityInput) -> tuple[float, float, float]:
        if item.case_id == "broken":
            raise RuntimeError("judge down")
        return (1.0, 1.0, 1.0)

    saved = json.loads(
        _written(
            tmp_path / "errors.json", [_audible_case("ok", media), _audible_case("broken", media)], judge
        ).read_text(encoding="utf-8")
    )
    by_id = {record["id"]: record for record in saved["cases"]}
    assert by_id["broken"]["quality"] == {"picture": None, "natural": None, "invented": None}
    assert "judge down" in by_id["broken"]["quality_error"]
    assert by_id["broken"]["passed"] is True
    assert saved["aggregate"]["quality"]["picture"] == pytest.approx(1.0)


def test_geval_errors_are_caught_per_metric_and_the_key_comes_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_keys: list[str | None] = []

    class FakeGEval:
        def __init__(self, *, name: str, **_kwargs: object) -> None:
            self.name = name
            self.score: float | None = None

        def measure(self, _case: object, _show_indicator: bool = True) -> None:
            seen_keys.append(os.environ.get("OPENAI_API_KEY"))
            if self.name == "natural":
                raise RuntimeError("rate limited")
            self.score = 0.75

    class FakeTestCase:
        def __init__(self, **_kwargs: object) -> None:
            pass

    metrics_mod = types.ModuleType("deepeval.metrics")
    metrics_mod.GEval = FakeGEval  # type: ignore[attr-defined]
    case_mod = types.ModuleType("deepeval.test_case")
    case_mod.LLMTestCase = FakeTestCase  # type: ignore[attr-defined]
    case_mod.SingleTurnParams = types.SimpleNamespace(INPUT="input", ACTUAL_OUTPUT="actual_output")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "deepeval", types.ModuleType("deepeval"))
    monkeypatch.setitem(sys.modules, "deepeval.metrics", metrics_mod)
    monkeypatch.setitem(sys.modules, "deepeval.test_case", case_mod)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(quality_module, "_settings_openai_key", lambda: "sk-from-settings")

    scores = quality_module.score_case(QualityInput("c", [], "", "", "line"))
    assert scores == {"picture": 0.75, "natural": None, "invented": 0.75}
    assert seen_keys == ["sk-from-settings"] * 3


def test_report_judge_sees_the_plays_rows_from_runs_checks(tmp_path: Path) -> None:
    media = tmp_path / "ok.mp4"
    _write_mp4(media, 6.0, silent=False)
    seen: list[list[dict[str, object]]] = []

    def judge(item: QualityInput) -> tuple[float, float, float]:
        seen.append(list(item.plays))
        return (1.0, 1.0, 1.0)

    case = _audible_case("ok", media)
    _written(tmp_path / "plays.json", [case], judge)
    assert not hasattr(report_module, "_plays")
    assert case.script is not None and case.plan is not None
    expected = plays(
        case.script,
        case.plan,
        case.seg_contexts,
        case.scenes,
        case.clip_seconds,
        segments=case.segments,
        drops=case.drops,
    )
    assert seen == [expected]
    assert expected[0]["block_id"] == "b1"
    assert expected[0]["clip_s"] == 3.0


def _written(dest: Path, cases: list[CaseInput], judge: Judge) -> Path:
    write_report(cases, dest, judge=judge)
    return dest


def _imports_deepeval(node: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any(alias.name.split(".")[0] == "deepeval" for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        return bool(node.module and node.module.split(".")[0] == "deepeval")
    return False


def _write_mp4(path: Path, seconds: float, *, silent: bool) -> None:
    if silent:
        audio = "anullsrc=channel_layout=mono:sample_rate=48000"
    else:
        # About -16 LUFS: inside the -18..-14 loudness band.
        audio = f"sine=frequency=1000:sample_rate=48000:duration={seconds},volume=4.5dB"
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=160x120:r=10:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            audio,
            "-t",
            str(seconds),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-2000:])


def test_must_say_matches_whole_words_and_word_forms() -> None:
    texts = ["Here's the first question about animations."]
    assert must_say_gate(["questions", "animation"], "ai", texts, [], []).passed is True
    # Substrings inside other words do not count.
    assert must_say_gate(["cat"], "ai", ["concatenate the cells"], [], []).detail["missing"] == ["cat"]
