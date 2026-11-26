"""Anchored AI narration in the agent: naming moments (vlm_context) and writing lines (spec B3)."""

from types import SimpleNamespace
from typing import Any, cast

import pytest
from langgraph.runtime import Runtime

from app.agent.nodes.script_writer import WrittenLines, _lines_kept, line_writer
from app.agent.nodes.vlm_context import NamedEvent, NamedEvents, kept_events, name_moments, vlm_context
from app.agent.revise import ScriptPatch, merge_script
from app.agent.state import Ctx
from app.contracts.pipeline import (
    AgentState,
    Attempt,
    EditPlan,
    EDLEntry,
    Event,
    Keyframe,
    Line,
    PreprocessResult,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    TranscriptContext,
    Word,
)
from app.shared.config import get_settings


@pytest.fixture(autouse=True)
def _anchored_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests cover the anchored path; it is off by default (config.anchored_narration)."""
    from app.shared.config import get_settings

    monkeypatch.setattr(get_settings(), "anchored_narration", True)


TEXT = "Open the File menu and pick Export as PNG."


class Fake:
    """A bundle that names moments and writes lines from queues, recording every call."""

    def __init__(
        self, lines: list[list[dict[str, Any]]] | None = None, named: list[dict[str, Any]] | None = None
    ):
        self.lines = list(lines or [])
        self.named = named or []
        self.calls: list[tuple[str, Any]] = []

    def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
        assert schema is WrittenLines
        self.calls.append((call.stage, messages))
        return WrittenLines.model_validate({"lines": self.lines.pop(0)})

    def see(self, call: Any, instructions: str, parts: list[dict[str, str]], schema: type[Any]) -> Any:
        assert schema is NamedEvents
        self.calls.append((call.stage, parts))
        return NamedEvents.model_validate({"events": self.named})

    def describe(
        self, call: Any, frame_uris: list[str], transcript: str, hints: dict[str, Any], *, instructions: str
    ) -> SegContext:
        self.calls.append(("describe", hints))
        return _ctx()


def _ctx(events: list[Event] | None = None) -> SegContext:
    return SegContext(
        seg_id="s1",
        label="exports a file",
        reasoning="",
        cuttable=False,
        min_dur=10,
        max_dur=10,
        max_speed=1,
        screen_text=["File", "Export", "PNG"],
        by="vlm",
        idle=False,
        events=events or [],
    )


def _pre() -> PreprocessResult:
    frames = [
        Keyframe(
            frame_id=f"f{t}", t=float(t), uri=f"gs://b/f{t}.jpg", diff=0.5 if t == 0 else 0.0, change=0.0
        )
        for t in range(10)
    ]
    frames[5] = frames[5].model_copy(update={"change": 0.05})  # the Export dialog opens at 5 s
    return PreprocessResult(
        mezz_uri="gs://b/m.mp4",
        audio_uri="gs://b/a.wav",
        duration=10.0,
        fps=10.0,
        width=8,
        height=8,
        words=[Word(w="export", start=5.2, end=5.6)],
        keyframes=frames,
        segments=[
            Segment(seg_id="s1", start=0.0, end=10.0, frame_ids=[f.frame_id for f in frames], active=True)
        ],
    )


def _block(text: str = TEXT, lines: list[Line] | None = None) -> ScriptBlock:
    return ScriptBlock(
        block_id="b1", text=text, seg_ids=["s1"], source_span=(0, 10), target_min=0, target_max=10, est_dur=4,
        lines=lines or [],
    )  # fmt: skip


def _state(**update: Any) -> AgentState:
    base = AgentState(
        run_id="r1",
        mode="review",
        voice="ai",
        voice_wps=2.0,
        pre=_pre(),
        seg_contexts=[_ctx([Event(t=0.0, what="opens the File menu"), Event(t=5.0, what="opens Export")])],
        transcript_ctx=TranscriptContext(steps=[], key_terms=["PNG"], drops=[]),
        script=Script(blocks=[_block()]),
        edit_plan=EditPlan(
            entries=[EDLEntry(seg_id="s1", src=(0, 10), action="keep", block_id="b1", reasoning="")]
        ),
        stage="done",
    )
    return base.model_copy(update=update)


def _runtime(bundle: Any, speak_line: Any = None) -> Runtime[Ctx]:
    return cast(
        Runtime[Ctx], SimpleNamespace(context=Ctx(bundle=bundle, workspace_id="ws", speak_line=speak_line))
    )


def _speaker(seconds: float = 2.0) -> Any:
    spoken: list[str] = []

    def speak(text: str) -> float:
        spoken.append(text)
        return seconds

    speak.spoken = spoken  # type: ignore[attr-defined]
    return speak


GOOD = [
    {"text": "Open the File menu.", "event_t": 0.0},
    {"text": "Pick Export as PNG.", "event_t": 5.0},
]


def test_the_writer_puts_each_line_on_a_named_moment_and_speaks_it() -> None:
    bundle, speak = Fake([GOOD]), _speaker()
    out = line_writer(_state(), _runtime(bundle, speak))
    block = out["script"].blocks[0]
    assert [(ln.text, ln.event_t) for ln in block.lines] == [
        ("Open the File menu.", 0.0),
        ("Pick Export as PNG.", 5.0),
    ]
    assert block.text == "Open the File menu. Pick Export as PNG." and block.est_dur == pytest.approx(4.0)
    assert out["clip_seconds"] == {"b1#0": 2.0, "b1#1": 2.0}
    assert speak.spoken == ["Open the File menu.", "Pick Export as PNG."]
    names = {c.name: c for c in out["checks"]}
    assert names["line_on_time"].passed and names["content_kept"].passed
    body = bundle.calls[0][1][1]["content"]
    assert (
        '"budget_words": 9' in body and '"speech": "export"' in body and '"TEXT": "Open the File menu' in body
    )


def test_a_bad_answer_gets_an_exact_repair_note() -> None:
    wrong = [{"text": "Open the File menu.", "event_t": 0.0}, {"text": "Pick Export.", "event_t": 4.0}]
    bundle = Fake([wrong, GOOD])
    out = line_writer(_state(), _runtime(bundle, _speaker()))
    assert len(bundle.calls) == 2
    repair = bundle.calls[1][1][-1]["content"]
    assert "line 2: 4.0 s is not an offered time; offered: 0.0, 5.0" in repair
    assert len(out["script"].blocks[0].lines) == 2


def test_a_line_that_runs_late_is_told_to_shorten_and_the_block_falls_back_after_the_budget() -> None:
    bundle = Fake([GOOD, GOOD, GOOD])
    out = line_writer(_state(), _runtime(bundle, _speaker(seconds=7.0)))  # 5 s of picture for 7.3 s
    assert len(bundle.calls) == 3
    assert "shorten to ≤" in bundle.calls[1][1][-1]["content"]
    assert out == {}  # one clip for the block, text unchanged


def test_switch_off_original_voice_or_no_line_speaker_change_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    bundle = Fake([GOOD])
    assert line_writer(_state(voice="original"), _runtime(bundle, _speaker())) == {}
    assert line_writer(_state(), _runtime(bundle, None)) == {}
    monkeypatch.setattr(get_settings(), "anchored_narration", False)
    assert line_writer(_state(), _runtime(bundle, _speaker())) == {}
    assert bundle.calls == []


def test_lines_that_still_fit_are_kept_without_a_model_call() -> None:
    lines = [Line(text="Open the File menu.", event_t=0.0), Line(text="Pick Export as PNG.", event_t=5.0)]
    state = _state(script=Script(blocks=[_block(" ".join(ln.text for ln in lines), lines)]))
    bundle = Fake([])
    out = line_writer(state, _runtime(bundle, _speaker()))
    assert bundle.calls == [] and out["script"].blocks[0].lines == lines
    assert out["clip_seconds"] == {"b1#0": 2.0, "b1#1": 2.0}  # measured: the checks judge them
    again = line_writer(state.model_copy(update=out), _runtime(bundle, _speaker()))
    assert again == {}


def test_a_scoped_fix_writes_lines_only_for_blocks_it_may_reword() -> None:
    bundle = Fake([GOOD])
    state = _state(
        fix_scope=["b9"], attempts_log={"script_writer": [Attempt(n=0, draft={}, issues=[], score=0)]}
    )
    assert line_writer(state, _runtime(bundle, _speaker())) == {}
    assert bundle.calls == []


def test_lines_that_break_a_hard_check_keep_the_earlier_text() -> None:
    repeated = [
        {"text": "Open the File menu here.", "event_t": 0.0},
        {"text": "Open the File menu here.", "event_t": 5.0},
    ]
    out = line_writer(_state(), _runtime(Fake([repeated]), _speaker()))
    assert out["script"].blocks[0].text == TEXT and out["script"].blocks[0].lines == []
    assert out["clip_seconds"] == {}
    assert next(c for c in out["checks"] if c.name == "no_repetition").passed


def test_content_kept_flags_lines_that_drop_the_earlier_names() -> None:
    thin = [{"text": "Open it.", "event_t": 0.0}, {"text": "Done.", "event_t": 5.0}]
    out = line_writer(_state(), _runtime(Fake([thin]), _speaker()))
    kept = next(c for c in out["checks"] if c.name == "content_kept")
    assert not kept.passed and '"PNG"' in kept.issues[0].evidence


# ---------- naming moments ----------


def test_kept_events_are_offered_narratable_and_one_per_time() -> None:
    named = [
        NamedEvent(t=5.0, what="opens Export", narratable=True),
        NamedEvent(t=5.0, what="again", narratable=True),
        NamedEvent(t=6.0, what="not offered", narratable=True),
        NamedEvent(t=0.0, what="cursor moves", narratable=False),
    ]
    assert kept_events([0.0, 5.0], named) == [Event(t=5.0, what="opens Export")]


def test_vlm_context_names_the_candidates_of_a_described_segment() -> None:
    bundle = Fake(
        named=[
            {"t": 0.0, "what": "File menu", "narratable": True},
            {"t": 5.0, "what": "opens Export", "narratable": True},
        ]
    )
    state = _state(seg_contexts=[], summary="known")
    out = vlm_context(state, _runtime(bundle))
    assert [(e.t, e.what) for e in out["seg_contexts"][0].events] == [
        (0.0, "File menu"),
        (5.0, "opens Export"),
    ]
    stage, parts = bundle.calls[1]
    assert stage == "vlm_moments"
    assert "CANDIDATE TIMES: [0.0, 5.0]" in parts[0]["text"]
    assert {"text": "Candidate t=0.0: no frame before (the start of the video)"} in parts
    assert {"frame": "gs://b/f4.jpg"} in parts and {"frame": "gs://b/f5.jpg"} in parts


def test_vlm_context_names_nothing_with_the_switch_off_or_the_original_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = Fake(named=[{"t": 0.0, "what": "File menu", "narratable": True}])
    out = vlm_context(_state(seg_contexts=[], summary="known", voice="original"), _runtime(bundle))
    assert out["seg_contexts"][0].events == []
    monkeypatch.setattr(get_settings(), "anchored_narration", False)
    out = vlm_context(_state(seg_contexts=[], summary="known"), _runtime(bundle))
    assert out["seg_contexts"][0].events == []
    assert [stage for stage, _ in bundle.calls] == ["describe", "describe"]


def test_a_failed_naming_call_leaves_the_segment_without_moments() -> None:
    class Broken(Fake):
        def see(self, call: Any, instructions: str, parts: list[dict[str, str]], schema: type[Any]) -> Any:
            from app.providers.errors import ProviderError

            raise ProviderError("down", retryable=False)

    state = _state(seg_contexts=[])
    assert name_moments(state, _runtime(Broken()), state.pre.segments[0], _ctx(), None) == []


# ---------- the script writer and lines ----------


def test_a_rewritten_block_loses_its_lines_and_an_unchanged_one_keeps_them() -> None:
    lines = [Line(text="Open it.", event_t=0.0)]
    draft = Script(blocks=[_block("Open it.", lines)])
    patched = merge_script(draft, ScriptPatch(blocks=[{"block_id": "b1", "text": "Open the menu."}]))  # type: ignore[list-item]
    assert isinstance(patched, Script) and patched.blocks[0].lines == []
    state = _state(script=draft)
    assert _lines_kept(state, draft).blocks[0].lines == lines
    other = Script(blocks=[_block("Something else.")])
    assert _lines_kept(state, other).blocks[0].lines == []


def test_old_lines_that_no_longer_fit_and_a_rewrite_that_breaks_a_check_leave_one_clip() -> None:
    late = [Line(text="Open the File menu.", event_t=0.0), Line(text="Pick Export as PNG.", event_t=5.0)]
    state = _state(
        script=Script(blocks=[_block(" ".join(ln.text for ln in late), late)]), clip_seconds={"b1": 9.0}
    )
    repeated = [
        {"text": "Open the File menu here.", "event_t": 0.0},
        {"text": "Open the File menu here.", "event_t": 5.0},
    ]

    def speak(text: str) -> float:
        return 7.0 if text in {ln.text for ln in late} else 2.0  # the old lines run late

    out = line_writer(state, _runtime(Fake([repeated]), speak))
    block = out["script"].blocks[0]
    assert block.lines == [] and block.text == "Open the File menu. Pick Export as PNG."
    assert out["clip_seconds"] == {"b1": 9.0}


def test_lines_that_leave_a_long_silence_are_sent_back_before_dead_air_rejects_them() -> None:
    late_only = [{"text": "Pick Export as PNG.", "event_t": 5.0}]
    bundle = Fake([late_only, GOOD])
    out = line_writer(_state(), _runtime(bundle, _speaker()))
    assert "line 1: 5.3 s with nothing said before it" in bundle.calls[1][1][-1]["content"]
    assert len(out["script"].blocks[0].lines) == 2
