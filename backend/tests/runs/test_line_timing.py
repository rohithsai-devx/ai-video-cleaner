"""Anchored lines in the shared timing path: timeline, checks and script lines (spec B0, B3, B4)."""

import pytest

from app.contracts.pipeline import (
    Drop,
    EditPlan,
    EDLEntry,
    Line,
    Proposal,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    TranscriptContext,
)
from app.runs import checks
from app.runs.anchoring import LEAD_S
from app.runs.script_lines import script_lines
from app.runs.timeline import narrate, plan_render, voiced_lines
from app.shared.config import get_settings


@pytest.fixture(autouse=True)
def _anchored_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests cover the anchored path; it is off by default (config.anchored_narration)."""
    from app.shared.config import get_settings

    monkeypatch.setattr(get_settings(), "anchored_narration", True)


SEGS = [Segment(seg_id="s1", start=0, end=10, frame_ids=[], active=True)]
CTXS = [
    SegContext(
        seg_id="s1", label="", reasoning="", cuttable=False, min_dur=10, max_dur=10, max_speed=1, by="vlm"
    )
]
LINES = [Line(text="Open the File menu.", event_t=0.0), Line(text="Pick Export.", event_t=5.0)]


def _block(block_id: str = "b1", lines: list[Line] | None = None, text: str = "") -> ScriptBlock:
    lines = LINES if lines is None else lines
    return ScriptBlock(
        block_id=block_id,
        text=" ".join(line.text for line in lines) if lines else text,
        seg_ids=["s1"],
        source_span=(0, 10),
        target_min=0,
        target_max=10,
        est_dur=3.0,
        lines=lines,
    )


def _plan(*spans: tuple[float, float, str | None]) -> EditPlan:
    return EditPlan(
        entries=[
            EDLEntry(seg_id="s1", src=(a, b), action="keep", block_id=block, reasoning="")
            for a, b, block in spans
        ]
    )


def _proposal(script: Script, plan: EditPlan) -> Proposal:
    return Proposal(
        run_id="r",
        version=1,
        source="agent",
        script=script,
        edit_plan=plan,
        seg_contexts=CTXS,
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[],
        flags=[],
    )


@pytest.fixture
def anchored_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "anchored_narration", False)


def test_voiced_lines_need_the_switch_lines_and_one_run_of_picture() -> None:
    script = Script(blocks=[_block()])
    assert voiced_lines(script, _plan((0, 10, "b1")).entries) == {"b1": LINES}
    split = _plan((0, 4, "b1"), (4, 6, "b2"), (6, 10, "b1"))
    assert voiced_lines(script, split.entries) == {}  # a split block keeps one clip
    assert voiced_lines(script, _plan((0, 10, "b1")).entries, anchored=False) == {}
    plain = Script(blocks=[_block(lines=[], text="One clip.")])
    assert voiced_lines(plain, _plan((0, 10, "b1")).entries) == {}


def test_narrate_places_lines_with_estimates_until_measured() -> None:
    clips, units = narrate(
        Script(blocks=[_block()]), _plan((0, 10, "b1")).entries, CTXS, None, 0, bounds={}, drops=[]
    )
    assert clips["b1#0"] == pytest.approx(4 / 2.0) and clips["b1#1"] == pytest.approx(2 / 2.0)
    assert [(u.audio_key, u.audio_offset, [p.src for p in u.pieces]) for u in units] == [
        ("b1#0", LEAD_S, [(0.0, 5.0)]),
        ("b1#1", LEAD_S, [(5.0, 10.0)]),
    ]


def test_b0_anchored_off_plans_exactly_todays_units(anchored_off: None) -> None:
    lined = _proposal(Script(blocks=[_block()]), _plan((0, 10, "b1")))
    plain = _proposal(
        Script(blocks=[_block(lines=[], text=lined.script.blocks[0].text)]), _plan((0, 10, "b1"))
    )
    got = plan_render(lined, voice="ai", fps=30, segments=SEGS, clip_seconds={"b1": 6.0})
    assert got == plan_render(plain, voice="ai", fps=30, segments=SEGS, clip_seconds={"b1": 6.0})
    assert [(u.audio_key, u.line) for u in got] == [("b1", None)]


def test_a_proposal_without_lines_plans_as_before() -> None:
    plain = _proposal(Script(blocks=[_block(lines=[], text="One clip.")]), _plan((0, 10, "b1")))
    units = plan_render(plain, voice="ai", fps=30, segments=SEGS, clip_seconds={"b1": 6.0})
    assert [(u.audio_key, u.line, u.audio_offset, [p.src for p in u.pieces]) for u in units] == [
        ("b1", None, 0.0, [(0.0, 10.0)])
    ]


def _line_check(clips: dict[str, float]) -> checks.CheckResult:
    script = Script(blocks=[_block()])
    return checks.line_on_time(
        script, _plan((0, 10, "b1")), CTXS, SEGS, "ai", 2.0, drops=[], clip_seconds=clips
    )


def test_line_on_time_passes_lines_that_fit_and_tells_the_writer_how_short_a_late_one_must_be() -> None:
    assert _line_check({"b1#0": 4.0, "b1#1": 3.0}).passed
    late = _line_check({"b1#0": 7.0, "b1#1": 3.0})  # 5 s of picture for 0.3 + 7 s of audio
    assert not late.passed and late.target == "script_writer"
    issue = late.issues[0]
    assert issue.where == "b1" and issue.check == "line_on_time"
    assert issue.fix.startswith("line 1: 7.0 s spoken; shorten to ≤ ")
    assert 'Line 1: "Open the File menu."' in issue.evidence
    assert "line_on_time" not in checks.SOFT_CHECKS
    assert checks.line_on_time(
        Script(blocks=[_block()]), _plan((0, 10, "b1")), CTXS, SEGS, "original", 2.0, drops=[]
    ).passed


def test_hold_bounded_leaves_line_holds_to_line_on_time_and_dead_air_counts_the_lead_in() -> None:
    script = Script(blocks=[_block()])
    plan = _plan((0, 10, "b1"))
    held = checks.hold_bounded(
        script, plan, CTXS, SEGS, "ai", 2.0, drops=[], clip_seconds={"b1#0": 7.0, "b1#1": 3.0}
    )
    assert held == []
    quiet = checks.dead_air(
        script, plan, CTXS, SEGS, "ai", 2.0, drops=[], pauses=True, clip_seconds={"b1#0": 0.5, "b1#1": 4.0}
    )
    # line 1 leaves 5 - 0.3 - 0.5 = 4.2 s quiet: under DEAD_AIR_S, so it passes
    assert quiet.passed
    one = Script(blocks=[_block(lines=[Line(text="Open it.", event_t=0.0)])])
    quiet = checks.dead_air(
        one, plan, CTXS, SEGS, "ai", 2.0, drops=[], pauses=True, clip_seconds={"b1#0": 0.5}
    )
    assert not quiet.passed  # 10 s of picture for 0.3 + 0.5 s: 9.2 s quiet
    assert "9.2 s" in quiet.issues[0].problem


def test_matching_clips_keeps_a_line_clip_while_its_line_reads_the_same() -> None:
    old = Script(blocks=[_block()])
    new = Script(blocks=[_block(lines=[LINES[0], Line(text="Pick Save.", event_t=5.0)])])
    kept = checks.matching_clips(old, new, {"b1#0": 4.0, "b1#1": 3.0, "b1": 9.0})
    assert kept == {"b1#0": 4.0}


def test_plays_and_script_lines_follow_the_line_units() -> None:
    script = Script(blocks=[_block()])
    plan = _plan((0, 10, "b1"))
    rows = checks.plays(script, plan, CTXS, [], {"b1#0": 4.0, "b1#1": 6.0}, segments=SEGS, drops=[])
    assert [(r["line"], r["clip_s"], r["hold_s"]) for r in rows] == [
        ("Open the File menu.", 4.0, 0.0),
        ("Pick Export.", 6.0, pytest.approx(6.3 - 5.0 / 0.85, abs=0.01)),
    ]
    lines = script_lines(
        _proposal(script, plan), voice="ai", segments=SEGS, clip_seconds={"b1#0": 4.0, "b1#1": 6.0}
    )
    assert lines[0].end == pytest.approx(0 + 2 * LEAD_S + 10.0)
    assert lines[0].overflow_s == pytest.approx(6.3 - 5.0 / 0.85)


def test_content_kept_is_soft_and_names_what_the_lines_left_out() -> None:
    before = _block(lines=[], text="Open the Export dialog, pick PNG and set 300 DPI.")
    after = _block(lines=[Line(text="Open Export.", event_t=0.0), Line(text="Pick PNG.", event_t=5.0)])
    result = checks.content_kept([(before, after, ["Export", "PNG", "DPI"])])
    assert not result.passed and "content_kept" in checks.SOFT_CHECKS
    assert '"DPI"' in result.issues[0].evidence
    assert checks.content_kept([(before, before, ["Export"])]).passed


def test_drops_never_offer_line_picture_of_their_own() -> None:
    script = Script(blocks=[_block()])
    plan = _plan((0, 10, "b1"))
    _, units = narrate(
        script,
        plan.entries,
        CTXS,
        {"b1#0": 1.0, "b1#1": 1.0},
        0,
        bounds={},
        drops=[Drop(span=(20, 21), kind="filler", reason="")],
    )
    assert sum(u.seconds for u in units) == pytest.approx(10.0)


def test_lines_a_hand_edit_left_without_picture_fall_back_to_one_clip_everywhere() -> None:
    """A moment whose picture a hand edit cut: the block plays (and voices, and previews) one clip."""
    from app.runs.voice_clips import clip_targets
    from tests.pipeline.test_media import _Mem

    script = Script(blocks=[_block()])
    cut_moment = EditPlan(
        entries=[
            EDLEntry(seg_id="s1", src=(0, 4), action="keep", block_id="b1", reasoning=""),
            EDLEntry(seg_id="s1", src=(4, 10), action="cut", block_id=None, reasoning=""),
        ]
    )
    assert voiced_lines(script, cut_moment.entries) == {}
    proposal = _proposal(script, cut_moment)
    keys = [t.key for t in clip_targets(_Mem(), __import__("uuid").uuid4(), proposal, "coral")]
    assert keys == ["b1"]
    units = plan_render(proposal, voice="ai", fps=30, segments=SEGS, clip_seconds={})
    assert [u.audio_key for u in units if u.audio == "clip"] == ["b1"]


def test_seg_context_events_stay_out_of_the_describe_schema() -> None:
    assert "events" not in SegContext.model_json_schema()["properties"]
    ctx = SegContext.model_validate({**CTXS[0].model_dump(), "events": [{"t": 1.0, "what": "x"}]})
    assert ctx.events[0].what == "x" and ctx.model_dump()["events"] == [{"t": 1.0, "what": "x"}]
