"""Worked examples for the phase 3a pure functions.

Expected numbers are the table and the segment example in
.coding-powers/specs/phase3a.md. Nothing else is asserted as a result.
"""

from uuid import UUID

import pytest

from app.contracts.pipeline import Drop, EDLEntry, FixOptions, Keyframe, PreprocessResult, SegContext, Segment
from app.pipeline.segment import segment
from app.runs.checks import edl_valid
from app.runs.lifecycle import RunRef
from app.runs.timeline import MIN_SPEED, narrated_units, original_units
from app.shared.storage import GcsStorage
from tests.fixtures.engines import FixtureEngines
from tests.fixtures.stubs import stub_proposal, stub_words

_RUN = RunRef(
    id=UUID("00000000-0000-4000-8000-000000000001"),
    workspace_id=UUID("00000000-0000-4000-8000-000000000002"),
    video_id=UUID("00000000-0000-4000-8000-000000000003"),
    status="queued",
    stage=None,
    attempt=1,
    mode="review",
    duration_s=5.0,
)


def _ctx(
    min_dur: float, *, cuttable: bool, span: float, must_keep: list[tuple[float, float]] | None = None
) -> SegContext:
    return SegContext(
        seg_id="s",
        label="s",
        reasoning="",
        cuttable=cuttable,
        min_dur=float(min_dur),
        max_dur=float(span),
        max_speed=2,
        must_keep=must_keep or [],
        by="code",
    )


def _keep(span: float, *, block_id: str | None = "b", start: float = 0.0, speed: float = 1.0) -> EDLEntry:
    return EDLEntry(
        seg_id="s",
        src=(start, start + float(span)),
        action="speed" if speed != 1.0 else "keep",
        speed=speed,
        block_id=block_id,
        reasoning="kept",
    )


def _drop(start: float, end: float) -> Drop:
    return Drop(span=(start, end), kind="retake", reason="restarted")


def test_original_voice_cuts_drops_from_picture_and_sound_together() -> None:
    """A retake in the middle of a block becomes two units, each pairing a span with its own audio."""
    units = original_units([_keep(20)], [_drop(8, 11)], fps=30)
    assert [(u.audio, [p.src for p in u.pieces]) for u in units] == [
        ("source", [(0.0, 8.0)]),
        ("source", [(11.0, 20.0)]),
    ]
    assert sum(u.seconds for u in units) == 17


def test_original_voice_skips_cut_entries_and_keeps_the_agents_speed() -> None:
    cut = EDLEntry(seg_id="s", src=(0.0, 5.0), action="cut", reasoning="idle")
    sped = _keep(4, start=5.0, speed=2.0)
    [unit] = original_units([cut, sped], [], fps=30)
    assert unit.pieces[0].src == (5.0, 9.0)
    assert unit.pieces[0].speed == 2.0
    assert unit.seconds == 2


def test_cut_points_snap_to_frames_and_sub_frame_slivers_vanish() -> None:
    units = original_units([_keep(2)], [_drop(0.98, 1.0), _drop(1.004, 1.03)], fps=10)
    assert [p.src for u in units for p in u.pieces] == [(0.0, 1.0), (1.0, 2.0)]


def test_ai_voice_pairs_each_block_with_its_clip_and_pads_or_holds() -> None:
    ctx = _ctx(1, cuttable=False, span=4)
    long_picture = narrated_units([_keep(4)], [ctx], {"b": 2.5}, fps=10, bounds={}, drops=[])
    assert long_picture[0].audio == "clip" and long_picture[0].seconds == 4  # clip padded with silence
    long_clip = narrated_units([_keep(4)], [ctx], {"b": 6.0}, fps=10, bounds={}, drops=[])
    held = long_clip[0].pieces[-1]  # slowed to MIN_SPEED first, then the last frame holds the rest
    assert held.speed == pytest.approx(MIN_SPEED) and held.freeze_s == pytest.approx(6 - 4 / MIN_SPEED)
    assert long_clip[0].seconds == pytest.approx(6)


def test_ai_voice_trim_never_drops_a_must_keep_span() -> None:
    ctx = _ctx(1, cuttable=True, span=10, must_keep=[(5.0, 7.0)])
    [unit] = narrated_units([_keep(10)], [ctx], {"b": 3.0}, fps=10, bounds={}, drops=[])
    assert unit.pieces[0].src == (4.0, 7.0)  # end trimmed to the must_keep, then the start toward 3 s


def test_ai_voice_entries_without_a_block_play_silence() -> None:
    ctx = _ctx(1, cuttable=True, span=10)
    units = narrated_units(
        [_keep(2, block_id=None), _keep(2, start=2.0)], [ctx], {"b": 2.0}, fps=10, bounds={}, drops=[]
    )
    assert [(u.audio, u.block_id) for u in units] == [("silence", None), ("clip", "b")]


def test_segment_worked_example() -> None:
    frames = [
        Keyframe(frame_id="f0", t=0, uri="f", diff=0),
        Keyframe(frame_id="f1", t=1, uri="f", diff=0.1),
        Keyframe(frame_id="f2", t=2, uri="f", diff=0.9),
        Keyframe(frame_id="f3", t=3, uri="f", diff=0.1),
        Keyframe(frame_id="f4", t=4, uri="f", diff=0.1),
        Keyframe(frame_id="f5", t=5, uri="f", diff=0),
    ]
    segs = segment(frames, end_s=5)
    assert [(s.start, s.end, s.active) for s in segs] == [(0.0, 2.0, False), (2.0, 5.0, True)]
    # The frame at the cut belongs to the later segment, so the first stays inactive.
    assert [s.frame_ids for s in segs] == [["f0", "f1"], ["f2", "f3", "f4"]]


def test_stub_words_one_per_whole_second() -> None:
    assert [(w.w, w.start, w.end) for w in stub_words(3)] == [
        ("word", 0.0, 0.5),
        ("word", 1.0, 1.5),
        ("word", 2.0, 2.5),
    ]


def test_stub_words_under_one_second() -> None:
    assert [(w.w, w.start, w.end) for w in stub_words(0.4)] == [("word", 0.0, 0.4)]


def _pre(segments: list[Segment], duration: float) -> PreprocessResult:
    return PreprocessResult(
        mezz_uri="m",
        audio_uri="a",
        duration=duration,
        fps=1,
        width=1,
        height=1,
        words=stub_words(duration),
        keyframes=[],
        segments=segments,
    )


def test_stub_proposal_from_worked_segments() -> None:
    segments = [
        Segment(seg_id="seg_01", start=0.0, end=2.0, frame_ids=["f0", "f1"], active=False),
        Segment(seg_id="seg_02", start=2.0, end=5.0, frame_ids=["f2", "f3", "f4"], active=True),
    ]
    out = stub_proposal(_RUN, _pre(segments, 5))
    assert [(c.seg_id, c.by, c.cuttable, c.min_dur, c.max_dur, c.max_speed) for c in out.seg_contexts] == [
        ("seg_01", "code", False, 2, 2, 2),
        ("seg_02", "code", True, 2, 3, 2),
    ]
    assert len(out.script.blocks) == 1
    block = out.script.blocks[0]
    assert block.seg_ids == ["seg_01", "seg_02"]
    assert block.source_span == (0.0, 5.0)
    assert block.target_min == 4
    assert block.target_max == 5
    assert [(e.seg_id, e.src, e.action, e.speed, e.freeze_s) for e in out.edit_plan.entries] == [
        ("seg_01", (0.0, 2.0), "keep", 1, 0),
        ("seg_02", (2.0, 5.0), "keep", 1, 0),
    ]
    check = edl_valid(out.edit_plan, out.seg_contexts, 5)
    assert check.passed, check.message


def test_stub_proposal_empty_segments_cover_the_duration() -> None:
    out = stub_proposal(_RUN, _pre([], 5))
    assert len(out.seg_contexts) == 1
    ctx = out.seg_contexts[0]
    assert (ctx.by, ctx.cuttable, ctx.min_dur, ctx.max_dur, ctx.max_speed) == ("code", False, 2, 5, 2)
    assert len(out.script.blocks) == 1
    assert out.script.blocks[0].seg_ids == [ctx.seg_id]
    assert out.script.blocks[0].source_span == (0.0, 5.0)
    assert [(e.src, e.action, e.speed, e.freeze_s, e.seg_id) for e in out.edit_plan.entries] == [
        ((0.0, 5.0), "keep", 1, 0, ctx.seg_id)
    ]
    check = edl_valid(out.edit_plan, out.seg_contexts, 5)
    assert check.passed, check.message


async def test_fixture_engine_respects_disabled_fixes() -> None:
    storage = GcsStorage(bucket="b", emulator_host="localhost:9")
    output = await FixtureEngines(storage).propose(
        _RUN,
        _pre([], 5),
        voice="ai",
        fix_options=FixOptions(pauses=False, filler=False, retakes=False, slow_parts=False),
    )

    assert output.transcript_ctx.drops == []
    assert all(entry.action == "keep" for entry in output.edit_plan.entries)
    assert next(check for check in output.checks if check.name == "fix_options_respected").passed is True
