"""Line-anchored narration, phase A: candidate moments, line validation, placement, timing check."""

import pytest

from app.contracts.pipeline import Drop, EDLEntry, SegContext, Segment
from app.runs.anchoring import (
    LEAD_S,
    BlockPlacement,
    Line,
    candidate_moments,
    kept_seconds,
    line_on_time,
    moment_budgets,
    place_block,
    validate_lines,
)
from app.runs.holds import MAX_HOLD_S
from app.runs.timeline import MIN_SPEED, narrated_units

WPS = 2.0


def _seg(seg_id: str, start: float, end: float) -> Segment:
    return Segment(seg_id=seg_id, start=start, end=end, frame_ids=[], active=True)


def _ctx(
    seg_id: str,
    *,
    cuttable: bool = True,
    min_dur: float = 1.0,
    max_speed: float = 2.0,
    must_keep: list[tuple[float, float]] | None = None,
    idle: bool = False,
) -> SegContext:
    return SegContext(
        seg_id=seg_id,
        label="",
        reasoning="",
        cuttable=cuttable,
        min_dur=min_dur,
        max_dur=60.0,
        max_speed=max_speed,
        must_keep=must_keep or [],
        by="vlm",
        idle=idle,
    )


def _entry(seg_id: str, start: float, end: float, block: str | None = "b1", action: str = "keep") -> EDLEntry:
    return EDLEntry(seg_id=seg_id, src=(start, end), action=action, block_id=block, reasoning="")  # type: ignore[arg-type]


def _changes(values: dict[float, float], last: int = 30) -> list[tuple[float, float]]:
    return [(float(t), values.get(float(t), 0.0)) for t in range(last)]


# ---------- candidates ----------


def test_candidates_merge_closer_than_merge_gap_keeping_the_earlier() -> None:
    segs, ctxs = [_seg("s1", 0, 20)], [_ctx("s1")]
    entries = [_entry("s1", 0, 20)]
    out = candidate_moments(_changes({5: 0.2, 6: 0.9}), segs, ctxs, entries, [], threshold=0.1)
    assert out == [0.0, 5.0]  # 6 is 1 s after 5: merged into the earlier one
    out = candidate_moments(_changes({5: 0.2, 7: 0.9}), segs, ctxs, entries, [], threshold=0.1)
    assert out == [0.0, 5.0, 7.0]  # 2 s apart: both stay


def test_candidates_skip_idle_segments_cut_entries_and_drops() -> None:
    segs = [_seg("s1", 0, 10), _seg("s2", 10, 20)]
    ctxs = [_ctx("s1"), _ctx("s2", idle=True)]
    entries = [
        _entry("s1", 0, 4),
        _entry("s1", 4, 6, block=None, action="cut"),
        _entry("s1", 6, 10),
        _entry("s2", 10, 20),
    ]
    drops = [Drop(span=(8.0, 9.5), kind="filler", reason="")]
    changes = _changes({3: 0.5, 5: 0.5, 9: 0.5, 15: 0.5})
    out = candidate_moments(changes, segs, ctxs, entries, drops, threshold=0.1)
    # 5 is cut, 9 is in a drop, 15 is in an idle segment, and s2 gives no segment start
    assert out == [0.0, 3.0]


def test_cap_keeps_the_largest_changes_and_the_segment_start() -> None:
    segs, ctxs = [_seg("s1", 0, 6)], [_ctx("s1")]
    entries = [_entry("s1", 0, 6)]  # 6 s: 3 candidates
    changes = [(0.0, 0.0), (2.0, 0.3), (4.0, 0.9), (5.6, 0.5)]
    out = candidate_moments(changes, segs, ctxs, entries, [], threshold=0.1)
    assert out == [0.0, 4.0, 5.6]  # 2.0 is the smallest change and goes


def test_every_kept_segment_start_is_a_candidate() -> None:
    segs = [_seg("s1", 0, 10), _seg("s2", 10, 12)]
    ctxs = [_ctx("s1"), _ctx("s2")]
    entries = [_entry("s1", 2, 10), _entry("s2", 10.4, 12)]
    changes = _changes({7: 0.9, 11: 0.9}, last=12)
    out = candidate_moments(changes, segs, ctxs, entries, [], threshold=0.1)
    # each segment starts where the block's picture of it starts; 11 merges into s2's start (10.4)
    assert out == [2.0, 7.0, 10.4]


# ---------- budgets and validation ----------


def test_budgets_use_kept_picture_up_to_the_next_moment() -> None:
    entries = [_entry("s1", 0, 3), _entry("s1", 5, 10)]
    assert kept_seconds(entries, 0, 7) == pytest.approx(5.0)
    # 0 -> 7: 5 s kept, minus LEAD_S, x 2 wps = 9; 7 -> end (10): 3 s -> 5
    assert moment_budgets([0.0, 7.0], entries, WPS) == [9, 5]


def test_validation_accepts_a_good_set_of_lines() -> None:
    entries = [_entry("s1", 0, 10)]
    lines = [Line("Open the File menu now please", 0.0), Line("Then pick Export as PNG", 5.0)]
    assert validate_lines(lines, [0.0, 3.0, 5.0], entries, WPS) == []


def test_validation_rejects_a_time_that_was_not_offered() -> None:
    entries = [_entry("s1", 0, 10)]
    notes = validate_lines([Line("Open it", 4.0)], [0.0, 3.0, 5.0], entries, WPS)
    assert notes == ["line 1: 4.0 s is not an offered time; offered: 0.0, 3.0, 5.0"]


def test_validation_rejects_times_out_of_order() -> None:
    entries = [_entry("s1", 0, 10)]
    notes = validate_lines([Line("Two", 5.0), Line("One", 3.0)], [0.0, 3.0, 5.0], entries, WPS)
    assert any(note.startswith("line 2: 3.0 s is not after line 1's 5.0 s") for note in notes)


def test_validation_allows_one_null_line_and_only_first() -> None:
    entries = [_entry("s1", 0, 10)]
    offered = [0.0, 3.0, 6.0]
    assert validate_lines([Line("Intro here", None), Line("Then this", 3.0)], offered, entries, WPS) == []
    notes = validate_lines([Line("This", 3.0), Line("Late intro", None)], offered, entries, WPS)
    assert "line 2: only the first line may have no event_t" in notes
    notes = validate_lines([Line("One", None), Line("Two", None)], offered, entries, WPS)
    assert "line 2: only the first line may have no event_t" in notes


def test_validation_enforces_the_budget_plus_one_word() -> None:
    entries = [_entry("s1", 0, 10)]
    offered = [0.0, 3.0]
    # line 1 runs 0 -> 3: (3 - 0.3) * 2 = 5 words, so 6 is allowed and 7 is not
    ok = [Line("one two three four five six", 0.0), Line("x", 3.0)]
    assert validate_lines(ok, offered, entries, WPS) == []
    long = [Line("one two three four five six seven", 0.0), Line("x", 3.0)]
    assert validate_lines(long, offered, entries, WPS) == ["line 1: 7 words, budget 5"]
    assert validate_lines([Line("  ", 0.0)], offered, entries, WPS) == ["line 1: empty"]


# ---------- placement ----------


def _place(
    lines: list[Line],
    clips: list[float],
    entries: list[EDLEntry],
    ctxs: list[SegContext],
    segs: list[Segment],
    fps: float = 0.0,
) -> BlockPlacement:
    return place_block(
        lines,
        clips,
        [f"b1#{i}" for i in range(len(lines))],
        entries,
        ctxs,
        fps,
        all_entries=entries,
        bounds={seg.seg_id: (seg.start, seg.end) for seg in segs},
        drops=[],
    )


def _audio_fits(placed: BlockPlacement, clips: list[float]) -> None:
    for unit in placed.units:
        if unit.audio == "clip":
            assert unit.block_id is not None
            index = int(unit.block_id.split("#")[1])
            assert unit.seconds >= LEAD_S + clips[index] - 1e-6


def test_exact_fit_plays_each_stretch_as_is() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1")]
    entries = [_entry("s1", 0, 10)]
    clips = [5.0 - LEAD_S, 5.0 - LEAD_S]
    placed = _place([Line("a", 0.0), Line("b", 5.0)], clips, entries, ctxs, segs)
    assert [(u.audio, u.block_id) for u in placed.units] == [("clip", "b1#0"), ("clip", "b1#1")]
    assert [p.src for u in placed.units for p in u.pieces] == [(0.0, 5.0), (5.0, 10.0)]
    assert all(p.speed == 1.0 and p.freeze_s == 0.0 for u in placed.units for p in u.pieces)
    assert [line.start for line in placed.lines] == pytest.approx([LEAD_S, 5.0 + LEAD_S])
    assert line_on_time(placed, WPS) == []
    _audio_fits(placed, clips)


def test_a_stretch_splits_across_entries_at_the_moment() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1", cuttable=False)]
    entries = [_entry("s1", 0, 3), _entry("s1", 5, 10)]
    clips = [4.0, 2.0]
    placed = _place([Line("a", 0.0), Line("b", 7.0)], clips, entries, ctxs, segs)
    assert [[p.src for p in u.pieces] for u in placed.units] == [[(0.0, 3.0), (5.0, 7.0)], [(7.0, 10.0)]]
    _audio_fits(placed, clips)


def test_a_long_line_slows_then_holds_and_the_next_line_stays_on_time() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1")]
    entries = [_entry("s1", 0, 10)]
    clips = [7.0 - LEAD_S, 4.0]  # stretch 1 is 5 s of picture for 7 s of audio
    placed = _place([Line("a", 0.0), Line("b", 5.0)], clips, entries, ctxs, segs)
    first = placed.units[0]
    assert first.pieces[0].speed == pytest.approx(MIN_SPEED)
    hold = 7.0 - 5.0 / MIN_SPEED
    assert first.pieces[-1].freeze_s == pytest.approx(hold)  # holds the frame just before 5.0
    assert first.pieces[-1].src[1] == 5.0
    assert first.seconds == pytest.approx(7.0)
    second = placed.lines[1]
    assert second.event_out == pytest.approx(7.0)  # the next moment moved later with the hold
    assert second.start == pytest.approx(7.0 + LEAD_S)
    assert placed.lines[0].hold_s == pytest.approx(hold)
    _audio_fits(placed, clips)


def test_line_on_time_fails_a_hold_longer_than_max_hold() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1")]
    entries = [_entry("s1", 0, 10)]
    placed = _place([Line("a", 0.0), Line("b", 5.0)], [7.0 - LEAD_S, 4.0], entries, ctxs, segs)
    assert placed.lines[0].hold_s > MAX_HOLD_S
    limit = 5.0 / MIN_SPEED + MAX_HOLD_S - LEAD_S
    assert line_on_time(placed, WPS) == [
        f"line 1: 6.7 s spoken; shorten to ≤ {limit:.1f} s (about {int(limit * WPS)} words)"
    ]
    # with word counts, the note uses the line's own pace: 10 words took 6.7 s
    assert line_on_time(placed, WPS, words=[10, 3]) == [
        f"line 1: 6.7 s spoken; shorten to ≤ {limit:.1f} s (about {int(10 * limit / 6.7)} words)"
    ]
    ok = _place([Line("a", 0.0), Line("b", 5.0)], [6.2, 4.0], entries, ctxs, segs)
    assert 0 < ok.lines[0].hold_s <= MAX_HOLD_S
    assert line_on_time(ok, WPS) == []


def test_a_short_line_shortens_a_cuttable_stretch_speed_first_then_tail() -> None:
    segs, ctxs = [_seg("s1", 0, 20)], [_ctx("s1", max_speed=1.25)]
    entries = [_entry("s1", 0, 20)]
    clips = [3.0 - LEAD_S, 4.0]  # stretch 1 is 10 s of picture for 3 s of audio: 5 s excess
    placed = _place([Line("a", 0.0), Line("b", 10.0)], clips, entries, ctxs, segs)
    first = placed.units[0]
    assert first.pieces[0].speed == pytest.approx(1.25)
    assert first.pieces[0].src == pytest.approx((0.0, 6.25))  # 10/1.25 = 8 s; 3 s more off the tail
    assert first.seconds == pytest.approx(3.0 + 2.0)  # audio plus MAX_SILENCE_S
    _audio_fits(placed, clips)


def test_a_short_line_never_shortens_through_must_keep_or_an_uncuttable_stretch() -> None:
    segs = [_seg("s1", 0, 20)]
    entries = [_entry("s1", 0, 20)]
    clips = [3.0 - LEAD_S, 4.0]
    fixed = _place([Line("a", 0.0), Line("b", 10.0)], clips, entries, [_ctx("s1", cuttable=False)], segs)
    assert fixed.units[0].pieces[0].src == (0.0, 10.0)
    assert fixed.units[0].pieces[0].speed == 1.0
    kept = _ctx("s1", max_speed=1.0, must_keep=[(0.0, 9.0)])
    held = _place([Line("a", 0.0), Line("b", 10.0)], clips, entries, [kept], segs)
    assert held.units[0].pieces[0].src == (0.0, 9.0)  # trimmed only to the end of must_keep
    floor = _ctx("s1", max_speed=1.0, min_dur=8.0)
    floored = _place([Line("a", 0.0), Line("b", 10.0)], clips, entries, [floor], segs)
    assert floored.units[0].pieces[0].src == (0.0, 8.0)  # never below min_dur


def test_an_intro_line_owns_the_picture_before_the_first_moment() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1", cuttable=False)]
    entries = [_entry("s1", 0, 10)]
    clips = [3.0, 5.0]
    placed = _place([Line("intro", None), Line("b", 4.0)], clips, entries, ctxs, segs)
    assert [[p.src for p in u.pieces] for u in placed.units] == [[(0.0, 4.0)], [(4.0, 10.0)]]
    assert placed.lines[0].event_out == 0.0
    assert placed.lines[1].event_out == pytest.approx(4.0)
    _audio_fits(placed, clips)


def test_picture_before_the_first_used_moment_plays_silent_without_an_intro() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1", cuttable=False)]
    entries = [_entry("s1", 0, 10)]
    placed = _place([Line("b", 4.0)], [5.0], entries, ctxs, segs)
    assert [(u.audio, [p.src for p in u.pieces]) for u in placed.units] == [
        ("silence", [(0.0, 4.0)]),
        ("clip", [(4.0, 10.0)]),
    ]


def test_a_block_with_no_moments_used_gives_todays_units() -> None:
    segs = [_seg("s1", 0, 10), _seg("s2", 10, 20)]
    ctxs = [_ctx("s1"), _ctx("s2")]
    entries = [_entry("s1", 0, 6), _entry("s2", 12, 15), _entry("s2", 15, 20, block="b2")]
    bounds = {seg.seg_id: (seg.start, seg.end) for seg in segs}
    block = entries[:2]
    placed = place_block(
        [Line("the whole block", None)],
        [11.0],
        ["b1#0"],
        block,
        ctxs,
        30.0,
        all_entries=entries,
        bounds=bounds,
        drops=[],
    )
    today = narrated_units(entries, ctxs, {"b1": 11.0}, 30.0, bounds=bounds, drops=[])
    want = [u for u in today if u.block_id == "b1"]
    assert [(u.pieces, u.audio) for u in placed.units] == [(u.pieces, u.audio) for u in want]
    assert [u.block_id for u in placed.units] == ["b1#0"]


def test_snapped_units_still_cover_their_audio() -> None:
    segs, ctxs = [_seg("s1", 0, 20)], [_ctx("s1")]
    entries = [_entry("s1", 0.013, 19.98)]
    clips = [2.11, 6.37, 1.02]
    lines = [Line("a", 0.013), Line("b", 4.0), Line("c", 9.0)]
    placed = _place(lines, clips, entries, ctxs, segs, fps=30.0)
    _audio_fits(placed, clips)
    for unit in placed.units:
        for piece in unit.pieces:
            assert round(piece.src[0] * 30) == pytest.approx(piece.src[0] * 30)
