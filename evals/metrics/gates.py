"""Delivery, guards, and must-haves. Every gate runs; quality is not one of them."""

import json
import math
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness.map import MappedPiece, map_units

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import (
    CheckResult,
    Drop,
    EditPlan,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    Span,
    Word,
)
from app.runs.checks import no_repetition
from app.runs.holds import MAX_HOLD_S, long_holds
from app.runs.packet import Scene
from app.runs.timeline import Unit
from metrics.cost import ProviderCall

# Code gates in the order that sets the case pass bit. Quality is not in this list.
CODE_GATES: tuple[str, ...] = (
    "delivery",
    "freeze",
    "dead_air",
    "loudness",
    "repeated_phrase",
    "must_go",
    "must_keep",
    "must_say",
)

_MIN_OUTPUT_S = 5.0
_DELIVERY_SLACK_S = 5.0
_DEAD_AIR_S = 5.0
_SILENCE_NOISE = "-40dB"
_LOUDNESS_LOW = -18.0
_LOUDNESS_HIGH = -14.0
_TRUE_PEAK_MAX = -1.0
_PHRASE_WORDS = 5
_WORD = re.compile(r"[\w']+")
_SILENCE_START = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*([0-9.]+)")
_SILENCE_DURATION = re.compile(r"silence_duration:\s*([0-9.]+)")
_FREEZE_START = re.compile(r"freeze_start:\s*([0-9.]+)")
_FREEZE_END = re.compile(r"freeze_end:\s*([0-9.]+)")
_FREEZE_DURATION = re.compile(r"freeze_duration:\s*([0-9.]+)")


class MissingToolError(RuntimeError):
    """ffmpeg or ffprobe is not installed. A setup problem, not a failed delivery."""


@dataclass
class CaseInput:
    """One rendered case. Gates read the file, the units, the script, and the must-have lists.

    ``plan``, ``seg_contexts``, ``scenes``, ``clip_seconds``, ``segments`` and ``drops`` feed
    ``app.runs.checks.plays`` for the judge's rows; they never touch a gate.
    """

    case_id: str
    clip_s: float
    units: Sequence[Unit] = ()
    output: Path | None = None
    voice: VoiceMode = "ai"
    fps: float = 30.0
    must_go: Sequence[Sequence[float]] = ()
    must_keep: Sequence[Sequence[float]] = ()
    must_say: Sequence[str] = ()
    script: Script | None = None
    plan: EditPlan | None = None
    seg_contexts: Sequence[SegContext] = ()
    scenes: Sequence[Scene] = ()
    clip_seconds: Mapping[str, float] | None = None
    segments: Sequence[Segment] = ()
    drops: Sequence[Drop] = ()
    words: Sequence[Word] = ()
    checks: Sequence[CheckResult] = ()
    # Names of the checks in final state.checks that have passed=false (report only).
    failed_checks: Sequence[str] = ()
    notes: str = ""
    transcript: str = ""
    attempts_log: Mapping[str, Sequence[Any]] = field(default_factory=dict)
    calls: Sequence[ProviderCall] = ()
    # The agent's own accept rule (agent.py): auto-rendered when True, sent to review otherwise.
    accepted: bool = False

    @property
    def texts(self) -> list[str]:
        return [] if self.script is None else [block.text for block in self.script.blocks]


@dataclass(frozen=True)
class GateResult:
    """``passed`` is None when the gate is n/a: neither a pass nor a fail, and left out of pass rates."""

    name: str
    passed: bool | None
    detail: dict[str, Any]

    @property
    def status(self) -> str:
        if self.passed is None:
            return "n/a"
        return "pass" if self.passed else "fail"


@dataclass(frozen=True)
class CaseGates:
    passed: bool
    first_failed: str | None
    gates: tuple[GateResult, ...]
    would_block: bool
    output_s: float | None
    raw_s: float
    longest_freeze_s: float
    freezedetect_s: float | None


@dataclass(frozen=True)
class _Probe:
    has_video: bool
    has_audio: bool
    duration_s: float | None
    error: str | None


@dataclass(frozen=True)
class _Measured:
    probe: _Probe
    longest_silence_s: float | None
    integrated_lufs: float | None
    true_peak_dbtp: float | None
    freezedetect_s: float | None
    error: str | None


def evaluate(case: CaseInput) -> CaseGates:
    """Run every code gate. The pass bit is the first failure, not a quality score."""
    measured = measure_output(case.output)
    texts = case.texts
    gates = _cut_gates_n_a_when_must_keep_fails(
        (
            _delivery(measured, case.clip_s),
            freeze_gate(case.units),
            _dead_air(measured),
            _loudness(measured),
            repeated_phrase_gate(texts, case.voice),
            must_go_gate(case.units, case.must_go, case.fps),
            must_keep_gate(case.units, case.must_keep, case.fps),
            must_say_gate(case.must_say, case.voice, texts, case.words, case.units),
        )
    )
    first = next((gate.name for gate in gates if gate.passed is False), None)
    duration = measured.probe.duration_s
    return CaseGates(
        passed=first is None,
        first_failed=first,
        gates=gates,
        would_block=would_block(case.checks),
        output_s=duration,
        raw_s=case.clip_s,
        longest_freeze_s=longest_freeze_s(case.units),
        freezedetect_s=measured.freezedetect_s,
    )


# Gates that judge the cut itself. When must_keep fails, the cut has dropped what must stay, so these
# verdicts on it say little, and reporting them as failures would hide the real one. Freeze is not one:
# a held frame is a render fault whatever was cut, and hiding it undercounted freezes.
_CUT_GATES: frozenset[str] = frozenset({"repeated_phrase", "must_go"})


def _cut_gates_n_a_when_must_keep_fails(gates: tuple[GateResult, ...]) -> tuple[GateResult, ...]:
    if not any(gate.name == "must_keep" and gate.passed is False for gate in gates):
        return gates
    return tuple(
        GateResult(gate.name, None, {**gate.detail, "reason": "must_keep failed"})
        if gate.name in _CUT_GATES
        else gate
        for gate in gates
    )


def would_block(checks: Sequence[CheckResult]) -> bool:
    """True when any draft check has passed false. This does not replace the file gates."""
    return any(not check.passed for check in checks)


def freeze_gate(units: Sequence[Unit]) -> GateResult:
    """Fail when a unit's summed hold is over MAX_HOLD_S, as holds.long_holds counts it.

    Pixel freezedetect is not this gate.
    """
    longest = longest_freeze_s(units)
    narrated = [hold.block_id for hold in long_holds(units, [], [], [])]
    return GateResult(
        "freeze",
        longest <= MAX_HOLD_S + 1e-9,
        {"longest_freeze_s": longest, "limit_s": MAX_HOLD_S, "long_holds": narrated},
    )


def longest_freeze_s(units: Sequence[Unit]) -> float:
    """The largest per-unit sum of ``freeze_s``: the hold long_holds compares to MAX_HOLD_S."""
    return max((_unit_hold_s(unit) for unit in units), default=0.0)


def dead_air_gate(path: Path) -> GateResult:
    return _dead_air(measure_output(path))


def loudness_gate(path: Path) -> GateResult:
    return _loudness(measure_output(path))


def repeated_phrase_gate(texts: Sequence[str], voice: str) -> GateResult:
    """AI voice: a 5-word phrase or sentence inside a block, or the same 5-word phrase in two blocks."""
    if voice == "original":
        return GateResult("repeated_phrase", True, {"skipped": True})
    inside = no_repetition(_script(texts), "ai")
    across = _repeated_across(texts)
    return GateResult(
        "repeated_phrase",
        inside.passed and across is None,
        {"inside": None if inside.passed else inside.message, "across": across},
    )


def must_go_gate(units: Sequence[Unit], spans: Sequence[Sequence[float]], fps: float) -> GateResult:
    """Fail when any listed span overlaps a piece by more than one frame."""
    if not spans:
        return GateResult("must_go", True, {"playing": []})
    if fps <= 0:
        raise ValueError("fps must be positive")
    frame = 1.0 / fps
    mapped = map_units(units)
    playing = [
        _span_list(span)
        for span in spans
        if any(overlap_s(record.src, _span(span)) > frame for record in mapped)
    ]
    return GateResult("must_go", not playing, {"playing": playing})


def must_keep_gate(units: Sequence[Unit], spans: Sequence[Sequence[float]], _fps: float) -> GateResult:
    """Fail when a listed span's source overlap is under min(0.5s, half the span)."""
    if not spans:
        return GateResult("must_keep", True, {"short": []})
    mapped = map_units(units)
    short: list[dict[str, Any]] = []
    for span in spans:
        start, end = _span(span)
        needed = min(0.5, (end - start) / 2.0)
        overlap = sum(overlap_s(record.src, (start, end)) for record in mapped)
        if overlap < needed:
            short.append({"span": [start, end], "overlap_s": overlap, "needed_s": needed})
    return GateResult("must_keep", not short, {"short": short})


def must_say_gate(
    terms: Sequence[str],
    voice: str,
    texts: Sequence[str],
    words: Sequence[Word],
    units: Sequence[Unit],
) -> GateResult:
    if not terms:
        return GateResult("must_say", True, {"missing": []})
    if voice == "ai":
        blob = "\n".join(texts).casefold()
    else:
        blob = " ".join(_playing_words(words, map_units(units))).casefold()
    missing = [term for term in terms if not _says(term, blob)]
    return GateResult("must_say", not missing, {"missing": list(missing)})


# Endings a spoken term may take: "question" counts for "questions" and the other way round.
_ENDINGS = "(?:s|es|ed|ing)?"


def _says(term: str, blob: str) -> bool:
    """Whole-word match on the term or its stem, so a plural or tense change still counts."""
    word = term.casefold().strip()
    stem = re.sub(r"(?:es|s)$", "", word) if len(word) > 4 else word
    return any(re.search(rf"\b{re.escape(form)}{_ENDINGS}\b", blob) for form in {word, stem})


def measure_output(path: Path | None) -> _Measured:
    """ffprobe plus one ffmpeg pass for silence, loudness, and the freezedetect diagnostic."""
    if path is None or not path.is_file():
        return _failed("missing file")
    probe = _probe(path)
    if probe.error:
        return _Measured(probe, None, None, None, None, probe.error)
    log = _filter_log(path)
    if log is None:
        return _Measured(probe, None, None, None, None, "probe error")
    return _Measured(
        probe=probe,
        longest_silence_s=_longest_marked(
            log, _SILENCE_START, _SILENCE_END, _SILENCE_DURATION, probe.duration_s
        ),
        integrated_lufs=_summary_number(log, "I"),
        true_peak_dbtp=_summary_number(log, "Peak"),
        freezedetect_s=_longest_marked(log, _FREEZE_START, _FREEZE_END, _FREEZE_DURATION, probe.duration_s),
        error=None,
    )


def overlap_s(a: Span, b: Span) -> float:
    """Seconds two spans share. The one overlap helper for must_go and must_keep."""
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def _unit_hold_s(unit: Unit) -> float:
    return sum(piece.freeze_s for piece in unit.pieces)


def _delivery(measured: _Measured, clip_s: float) -> GateResult:
    probe = measured.probe
    duration = probe.duration_s
    ok = (
        probe.error is None
        and probe.has_video
        and probe.has_audio
        and duration is not None
        and duration >= _MIN_OUTPUT_S
        and duration <= clip_s + _DELIVERY_SLACK_S
    )
    return GateResult(
        "delivery",
        ok,
        {
            "has_video": probe.has_video,
            "has_audio": probe.has_audio,
            "duration_s": duration,
            "clip_s": clip_s,
            "error": probe.error,
        },
    )


def _dead_air(measured: _Measured) -> GateResult:
    silence = measured.longest_silence_s
    # A missing measurement cannot show the file is free of a long pause.
    passed = measured.error is None and silence is not None and silence <= _DEAD_AIR_S
    return GateResult("dead_air", passed, {"longest_silence_s": silence, "error": measured.error})


def _loudness(measured: _Measured) -> GateResult:
    integrated = measured.integrated_lufs
    peak = measured.true_peak_dbtp
    passed = _loudness_ok(integrated, peak) if measured.error is None else False
    return GateResult(
        "loudness",
        passed,
        {
            "integrated_lufs": _json_number(integrated),
            "true_peak_dbtp": _json_number(peak),
            "error": measured.error,
        },
    )


def _loudness_ok(integrated: float | None, peak: float | None) -> bool:
    if integrated is None or not math.isfinite(integrated):
        return False
    if integrated < _LOUDNESS_LOW or integrated > _LOUDNESS_HIGH:
        return False
    if peak is None:
        return False
    if math.isinf(peak):
        return peak < 0
    return math.isfinite(peak) and peak <= _TRUE_PEAK_MAX


def _failed(error: str) -> _Measured:
    return _Measured(_Probe(False, False, None, error), None, None, None, None, error)


def _probe(path: Path) -> _Probe:
    proc = _run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    )
    if proc.returncode != 0:
        return _Probe(False, False, None, "probe error")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return _Probe(False, False, None, "probe error")
    streams = data.get("streams") if isinstance(data, dict) else None
    if not isinstance(streams, list):
        return _Probe(False, False, None, "probe error")
    has_video = any(isinstance(stream, dict) and stream.get("codec_type") == "video" for stream in streams)
    has_audio = any(isinstance(stream, dict) and stream.get("codec_type") == "audio" for stream in streams)
    return _Probe(has_video, has_audio, _duration(data), None)


def _duration(data: dict[str, Any]) -> float | None:
    candidates: list[Any] = []
    format_info = data.get("format")
    if isinstance(format_info, dict):
        candidates.append(format_info.get("duration"))
    streams = data.get("streams")
    if isinstance(streams, list):
        for stream in streams:
            if isinstance(stream, dict) and stream.get("codec_type") == "video":
                candidates.append(stream.get("duration"))
    for raw in candidates:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            return value
    return None


def _filter_log(path: Path) -> str | None:
    proc = _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-af",
            f"silencedetect=noise={_SILENCE_NOISE}:d=0,ebur128=peak=true:framelog=quiet",
            "-vf",
            "freezedetect=n=-60dB:d=0.1",
            "-f",
            "null",
            "-",
        ]
    )
    if proc.returncode != 0:
        return None
    return proc.stderr


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise MissingToolError(f"{args[0]} is not installed or not on PATH") from exc


def _summary_number(log: str, label: str) -> float | None:
    summary = log.rsplit("Summary:", 1)[-1]
    match = re.search(rf"^\s*{label}:\s*([+-]?(?:\d+(?:\.\d+)?|inf))\b", summary, re.MULTILINE)
    if match is None:
        return None
    return float(match.group(1))


def _longest_marked(
    log: str,
    start_re: re.Pattern[str],
    end_re: re.Pattern[str],
    duration_re: re.Pattern[str],
    media_s: float | None,
) -> float:
    longest = 0.0
    open_start: float | None = None
    for line in log.splitlines():
        started = start_re.search(line)
        ended = end_re.search(line)
        duration = duration_re.search(line)
        if started and ended is None and duration is None:
            open_start = float(started.group(1))
        if duration is not None:
            longest = max(longest, float(duration.group(1)))
            open_start = None
        elif ended is not None and open_start is not None:
            longest = max(longest, float(ended.group(1)) - open_start)
            open_start = None
    if open_start is not None and media_s is not None:
        longest = max(longest, media_s - open_start)
    return longest


def _script(texts: Sequence[str]) -> Script:
    blocks = [
        ScriptBlock(
            block_id=f"b{index}",
            text=text,
            seg_ids=[],
            source_span=(0.0, 0.0),
            target_min=0.0,
            target_max=0.0,
            est_dur=0.0,
        )
        for index, text in enumerate(texts)
    ]
    return Script(blocks=blocks)


def _repeated_across(texts: Sequence[str]) -> str | None:
    seen: set[tuple[str, ...]] = set()
    for text in texts:
        phrases = _phrases(text)
        shared = phrases & seen
        if shared:
            return " ".join(next(iter(shared)))
        seen |= phrases
    return None


def _phrases(text: str) -> set[tuple[str, ...]]:
    tokens = [token.casefold() for token in _WORD.findall(text)]
    width = _PHRASE_WORDS
    return {tuple(tokens[index : index + width]) for index in range(len(tokens) - width + 1)}


def _playing_words(words: Sequence[Word], mapped: Sequence[MappedPiece]) -> list[str]:
    spoken: list[tuple[float, str]] = []
    for word in words:
        if _midpoint_plays(mapped, (word.start + word.end) / 2.0):
            spoken.append((word.start, word.w))
    spoken.sort(key=lambda item: item[0])
    return [text for _, text in spoken]


def _midpoint_plays(mapped: Sequence[MappedPiece], midpoint: float) -> bool:
    return any(start <= midpoint <= end for start, end in (record.src for record in mapped))


def _span(span: Sequence[float]) -> Span:
    return (float(span[0]), float(span[1]))


def _span_list(span: Sequence[float]) -> list[float]:
    start, end = _span(span)
    return [start, end]


def _json_number(value: float | None) -> float | str | None:
    if value is None or math.isnan(value):
        return None
    if math.isinf(value):
        return "-inf" if value < 0 else "inf"
    return value
