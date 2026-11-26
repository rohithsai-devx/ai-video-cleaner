"""Line-anchored narration: candidate moments, line validation, placement, timing check, and the
phase B pure parts (segment candidates, naming frames, offered moments, re-split, content kept)."""

import pytest

from app.contracts.pipeline import (
    Drop,
    EDLEntry,
    Event,
    Keyframe,
    Line,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
)
from app.runs.anchoring import (
    LEAD_S,
    BlockPlacement,
    candidate_moments,
    content_kept,
    kept_seconds,
    line_on_time,
    moment_budgets,
    name_frames,
    offered_moments,
    place_block,
    quiet_notes,
    resplit,
    retext,
    segment_candidates,
    split_sentences,
    validate_lines,
    with_lines_of,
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
    lines = [
        Line(text="Open the File menu now please", event_t=0.0),
        Line(text="Then pick Export as PNG", event_t=5.0),
    ]
    assert validate_lines(lines, [0.0, 3.0, 5.0], entries, WPS) == []


def test_validation_rejects_a_time_that_was_not_offered() -> None:
    entries = [_entry("s1", 0, 10)]
    notes = validate_lines([Line(text="Open it", event_t=4.0)], [0.0, 3.0, 5.0], entries, WPS)
    assert notes == ["line 1: 4.0 s is not an offered time; offered: 0.0, 3.0, 5.0"]


def test_validation_rejects_times_out_of_order() -> None:
    entries = [_entry("s1", 0, 10)]
    notes = validate_lines(
        [Line(text="Two", event_t=5.0), Line(text="One", event_t=3.0)], [0.0, 3.0, 5.0], entries, WPS
    )
    assert any(note.startswith("line 2: 3.0 s is not after line 1's 5.0 s") for note in notes)


def test_validation_allows_one_null_line_and_only_first() -> None:
    entries = [_entry("s1", 0, 10)]
    offered = [0.0, 3.0, 6.0]
    assert (
        validate_lines(
            [Line(text="Intro here", event_t=None), Line(text="Then this", event_t=3.0)],
            offered,
            entries,
            WPS,
        )
        == []
    )
    notes = validate_lines(
        [Line(text="This", event_t=3.0), Line(text="Late intro", event_t=None)], offered, entries, WPS
    )
    assert "line 2: only the first line may have no event_t" in notes
    notes = validate_lines(
        [Line(text="One", event_t=None), Line(text="Two", event_t=None)], offered, entries, WPS
    )
    assert "line 2: only the first line may have no event_t" in notes


def test_validation_enforces_the_budget_plus_one_word() -> None:
    entries = [_entry("s1", 0, 10)]
    offered = [0.0, 3.0]
    # line 1 runs 0 -> 3: (3 - 0.3) * 2 = 5 words, so 6 is allowed and 7 is not
    ok = [Line(text="one two three four five six", event_t=0.0), Line(text="x", event_t=3.0)]
    assert validate_lines(ok, offered, entries, WPS) == []
    long = [Line(text="one two three four five six seven", event_t=0.0), Line(text="x", event_t=3.0)]
    assert validate_lines(long, offered, entries, WPS) == ["line 1: 7 words, budget 5"]
    assert validate_lines([Line(text="  ", event_t=0.0)], offered, entries, WPS) == ["line 1: empty"]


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
        "b1",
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
            assert unit.block_id == "b1" and unit.line is not None
            assert unit.audio_key == f"b1#{unit.line}"
            assert unit.audio_offset == pytest.approx(LEAD_S)
            assert unit.seconds >= unit.audio_offset + clips[unit.line] - 1e-6


def test_exact_fit_plays_each_stretch_as_is() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1")]
    entries = [_entry("s1", 0, 10)]
    clips = [5.0 - LEAD_S, 5.0 - LEAD_S]
    placed = _place([Line(text="a", event_t=0.0), Line(text="b", event_t=5.0)], clips, entries, ctxs, segs)
    assert [(u.audio, u.audio_key) for u in placed.units] == [("clip", "b1#0"), ("clip", "b1#1")]
    assert [p.src for u in placed.units for p in u.pieces] == [(0.0, 5.0), (5.0, 10.0)]
    assert all(p.speed == 1.0 and p.freeze_s == 0.0 for u in placed.units for p in u.pieces)
    assert [line.start for line in placed.lines] == pytest.approx([LEAD_S, 5.0 + LEAD_S])
    assert line_on_time(placed, WPS) == []
    _audio_fits(placed, clips)


def test_a_stretch_splits_across_entries_at_the_moment() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1", cuttable=False)]
    entries = [_entry("s1", 0, 3), _entry("s1", 5, 10)]
    clips = [4.0, 2.0]
    placed = _place([Line(text="a", event_t=0.0), Line(text="b", event_t=7.0)], clips, entries, ctxs, segs)
    assert [[p.src for p in u.pieces] for u in placed.units] == [[(0.0, 3.0), (5.0, 7.0)], [(7.0, 10.0)]]
    _audio_fits(placed, clips)


def test_a_long_line_slows_then_holds_and_the_next_line_stays_on_time() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1")]
    entries = [_entry("s1", 0, 10)]
    clips = [7.0 - LEAD_S, 4.0]  # stretch 1 is 5 s of picture for 7 s of audio
    placed = _place([Line(text="a", event_t=0.0), Line(text="b", event_t=5.0)], clips, entries, ctxs, segs)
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
    placed = _place(
        [Line(text="a", event_t=0.0), Line(text="b", event_t=5.0)], [7.0 - LEAD_S, 4.0], entries, ctxs, segs
    )
    assert placed.lines[0].hold_s > MAX_HOLD_S
    limit = 5.0 / MIN_SPEED + MAX_HOLD_S - LEAD_S
    assert line_on_time(placed, WPS) == [
        f"line 1: 6.7 s spoken; shorten to ≤ {limit:.1f} s (about {int(limit * WPS)} words)"
    ]
    # with word counts, the note uses the line's own pace: 10 words took 6.7 s
    assert line_on_time(placed, WPS, words=[10, 3]) == [
        f"line 1: 6.7 s spoken; shorten to ≤ {limit:.1f} s (about {int(10 * limit / 6.7)} words)"
    ]
    ok = _place([Line(text="a", event_t=0.0), Line(text="b", event_t=5.0)], [6.2, 4.0], entries, ctxs, segs)
    assert 0 < ok.lines[0].hold_s <= MAX_HOLD_S
    assert line_on_time(ok, WPS) == []


def test_a_short_line_shortens_a_cuttable_stretch_speed_first_then_tail() -> None:
    segs, ctxs = [_seg("s1", 0, 20)], [_ctx("s1", max_speed=1.25)]
    entries = [_entry("s1", 0, 20)]
    clips = [3.0 - LEAD_S, 4.0]  # stretch 1 is 10 s of picture for 3 s of audio: 5 s excess
    placed = _place([Line(text="a", event_t=0.0), Line(text="b", event_t=10.0)], clips, entries, ctxs, segs)
    first = placed.units[0]
    assert first.pieces[0].speed == pytest.approx(1.25)
    assert first.pieces[0].src == pytest.approx((0.0, 6.25))  # 10/1.25 = 8 s; 3 s more off the tail
    assert first.seconds == pytest.approx(3.0 + 2.0)  # audio plus MAX_SILENCE_S
    _audio_fits(placed, clips)


def test_a_short_line_never_shortens_through_must_keep_or_an_uncuttable_stretch() -> None:
    segs = [_seg("s1", 0, 20)]
    entries = [_entry("s1", 0, 20)]
    clips = [3.0 - LEAD_S, 4.0]
    fixed = _place(
        [Line(text="a", event_t=0.0), Line(text="b", event_t=10.0)],
        clips,
        entries,
        [_ctx("s1", cuttable=False)],
        segs,
    )
    assert fixed.units[0].pieces[0].src == (0.0, 10.0)
    assert fixed.units[0].pieces[0].speed == 1.0
    kept = _ctx("s1", max_speed=1.0, must_keep=[(0.0, 9.0)])
    held = _place([Line(text="a", event_t=0.0), Line(text="b", event_t=10.0)], clips, entries, [kept], segs)
    assert held.units[0].pieces[0].src == (0.0, 9.0)  # trimmed only to the end of must_keep
    floor = _ctx("s1", max_speed=1.0, min_dur=8.0)
    floored = _place(
        [Line(text="a", event_t=0.0), Line(text="b", event_t=10.0)], clips, entries, [floor], segs
    )
    assert floored.units[0].pieces[0].src == (0.0, 8.0)  # never below min_dur


def test_an_intro_line_owns_the_picture_before_the_first_moment() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1", cuttable=False)]
    entries = [_entry("s1", 0, 10)]
    clips = [3.0, 5.0]
    placed = _place(
        [Line(text="intro", event_t=None), Line(text="b", event_t=4.0)], clips, entries, ctxs, segs
    )
    assert [[p.src for p in u.pieces] for u in placed.units] == [[(0.0, 4.0)], [(4.0, 10.0)]]
    assert placed.lines[0].event_out == 0.0
    assert placed.lines[1].event_out == pytest.approx(4.0)
    _audio_fits(placed, clips)


def test_picture_before_the_first_used_moment_plays_silent_without_an_intro() -> None:
    segs, ctxs = [_seg("s1", 0, 10)], [_ctx("s1", cuttable=False)]
    entries = [_entry("s1", 0, 10)]
    placed = _place([Line(text="b", event_t=4.0)], [5.0], entries, ctxs, segs)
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
        [Line(text="the whole block", event_t=None)],
        [11.0],
        "b1",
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
    assert [(u.audio_key, u.audio_offset) for u in placed.units] == [("b1#0", 0.0)]


def test_snapped_units_still_cover_their_audio() -> None:
    segs, ctxs = [_seg("s1", 0, 20)], [_ctx("s1")]
    entries = [_entry("s1", 0.013, 19.98)]
    clips = [2.11, 6.37, 1.02]
    lines = [Line(text="a", event_t=0.013), Line(text="b", event_t=4.0), Line(text="c", event_t=9.0)]
    placed = _place(lines, clips, entries, ctxs, segs, fps=30.0)
    _audio_fits(placed, clips)
    for unit in placed.units:
        for piece in unit.pieces:
            assert round(piece.src[0] * 30) == pytest.approx(piece.src[0] * 30)


# ---------- phase B: moments in the product ----------


def _kf(t: float, change: float | None, uri: str = "") -> Keyframe:
    return Keyframe(frame_id=f"f{t:g}", t=t, uri=uri or f"gs://b/f{t:g}.jpg", diff=0.0, change=change)


def test_segment_candidates_offer_its_start_and_big_changes_only() -> None:
    seg = _seg("s1", 10, 20)
    frames = [_kf(float(t), 0.0) for t in range(8, 22)]
    frames[5] = _kf(13.0, 0.01)  # a real change
    frames[9] = _kf(17.0, 0.001)  # below EVENT_CHANGE
    assert segment_candidates(seg, _ctx("s1"), frames) == [10.0, 13.0]
    assert segment_candidates(seg, _ctx("s1", idle=True), frames) == []  # idle: nothing to narrate
    old = [_kf(float(t), None) for t in range(8, 22)]
    assert segment_candidates(seg, _ctx("s1"), old) == []  # preprocessed before change existed


def test_name_frames_shows_the_previous_kept_picture_before_a_segment_start() -> None:
    frames = [_kf(float(t), 0.0) for t in range(0, 12)]
    seg = _seg("s2", 6, 12)
    before, after = name_frames(8.0, frames, seg, previous_kept_end=4.0)
    assert (before and before.t, after.t) == (7.0, 8.0)  # inside: the previous sample
    before, after = name_frames(6.0, frames, seg, previous_kept_end=4.0)
    assert (before and before.t, after.t) == (3.0, 6.0)  # start: the last kept frame before 4 s
    before, after = name_frames(0.0, frames, _seg("s1", 0, 6), previous_kept_end=None)
    assert before is None and after.t == 0.0  # the start of the video


def test_offered_moments_keep_only_what_still_plays() -> None:
    segs = [_seg("s1", 0, 10), _seg("s2", 10, 20)]
    ctxs = [_ctx("s1"), _ctx("s2", idle=True)]
    group = [_entry("s1", 2, 8), _entry("s2", 10, 20)]
    entries = [_entry("s1", 0, 2, action="cut"), *group]
    events = [
        Event(t=1.0, what="cut away"),
        Event(t=2.0, what="kept start"),
        Event(t=5.0, what="in a drop"),
        Event(t=6.0, what="kept"),
        Event(t=6.0, what="duplicate"),
        Event(t=9.0, what="trimmed tail"),
        Event(t=12.0, what="idle"),
    ]
    drops = [Drop(span=(4.5, 5.5), kind="filler", reason="")]
    got = offered_moments(events, group, entries, segs, ctxs, drops)
    assert [(e.t, e.what) for e in got] == [(2.0, "kept start"), (6.0, "kept")]


def test_split_sentences_like_the_metric_in_any_script() -> None:
    assert split_sentences("Open it. Then save! Done") == ["Open it.", "Then save!", "Done"]
    assert split_sentences('He said "go." Next?') == ['He said "go."', "Next?"]
    assert split_sentences("फ़ाइल खोलें। फिर सहेजें।") == ["फ़ाइल खोलें।", "फिर सहेजें।"]


def test_resplit_keeps_moments_by_position() -> None:
    lines = [
        Line(text="Intro here.", event_t=None),
        Line(text="Open it.", event_t=3.0),
        Line(text="Save.", event_t=6.0),
    ]
    edited = resplit(lines, "Intro here. Open the file. Save it now.")
    assert [(ln.text, ln.event_t) for ln in edited] == [
        ("Intro here.", None),
        ("Open the file.", 3.0),
        ("Save it now.", 6.0),
    ]
    # an added sentence follows the line before it: its stretch merges with that line's
    added = resplit(lines, "Intro here. Open it. Save. And close.")
    assert [(ln.text, ln.event_t) for ln in added][-1] == ("Save. And close.", 6.0)
    # a removed sentence frees its moment
    removed = resplit(lines, "Intro here. Open it.")
    assert [ln.event_t for ln in removed] == [None, 3.0]
    # a line of two sentences keeps both on its moment
    two = [Line(text="Open it. Look.", event_t=1.0), Line(text="Save.", event_t=4.0)]
    assert [(ln.text, ln.event_t) for ln in resplit(two, "Open it. Look closely. Save.")] == [
        ("Open it. Look closely.", 1.0),
        ("Save.", 4.0),
    ]
    assert resplit(lines, "") == [] and resplit([], "Anything.") == []
    assert resplit(lines, "Intro here. Open it. Save.") == lines


def test_retext_and_with_lines_of_take_moments_from_the_saved_version() -> None:
    lines = [Line(text="Open it.", event_t=3.0), Line(text="Save.", event_t=6.0)]
    block = ScriptBlock(
        block_id="b1", text="Open it. Save.", seg_ids=["s1"], source_span=(0, 10), target_min=0,
        target_max=10, est_dur=2, lines=lines,
    )  # fmt: skip
    assert retext(block, block.text) is block
    edited = retext(block, "Open  the file.   Save.")
    assert edited.text == "Open the file. Save." and [ln.event_t for ln in edited.lines] == [3.0, 6.0]
    old = Script(blocks=[block])
    forged = block.model_copy(
        update={
            "text": "Open it. Save.",
            "lines": [Line(text="Open it.", event_t=0.5), Line(text="Save.", event_t=1.0)],
        }
    )
    trusted = with_lines_of(old, Script(blocks=[forged]))
    assert [ln.event_t for ln in trusted.blocks[0].lines] == [3.0, 6.0]  # client moments are ignored


def test_a_block_with_lines_must_spell_its_text() -> None:
    with pytest.raises(ValueError, match="joined"):
        ScriptBlock(
            block_id="b1", text="Something else.", seg_ids=["s1"], source_span=(0, 1), target_min=0,
            target_max=1, est_dur=1, lines=[Line(text="Open it.", event_t=0.0)],
        )  # fmt: skip


def test_content_kept_is_the_share_of_earlier_terms_still_said() -> None:
    share, missing = content_kept(
        "Open the Export dialog and pick PNG at 300 DPI.",
        "Open Export. Pick PNG.",
        ["Export", "PNG", "DPI", "Layers"],
    )
    assert share == pytest.approx(2 / 3) and missing == ["DPI"]
    assert content_kept("Nothing named.", "Still nothing.", ["Export"]) == (1.0, [])
    assert content_kept("Uses export here.", "EXPORT again.", ["Export"]) == (1.0, [])


def test_offered_moments_merge_across_segments_like_candidates() -> None:
    segs = [_seg("s1", 0, 10), _seg("s2", 10, 20)]
    group = [_entry("s1", 0, 10), _entry("s2", 10, 20)]
    events = [Event(t=9.5, what="late in s1"), Event(t=10.0, what="s2 start"), Event(t=12.0, what="later")]
    got = offered_moments(events, group, group, segs, [_ctx("s1"), _ctx("s2")], [])
    assert [e.t for e in got] == [9.5, 12.0]


def test_quiet_notes_name_long_silences_before_and_after_lines() -> None:
    segs, ctxs = [_seg("s1", 0, 20)], [_ctx("s1", cuttable=False)]
    entries = [_entry("s1", 0, 20)]
    placed = _place([Line(text="b", event_t=8.0)], [2.0], entries, ctxs, segs)
    assert (
        placed.units[0].audio == "silence" and placed.units[0].block_id == "b1"
    )  # still the block's picture
    notes = quiet_notes(placed, WPS, 5.0)
    assert notes[0].startswith("line 1: 8.3 s with nothing said before it")
    assert notes[1].startswith("line 1: 9.7 s with nothing said after it; say about 10 more words")
    fits = _place([Line(text="a", event_t=0.0), Line(text="b", event_t=8.0)], [6.0, 9.0], entries, ctxs, segs)
    assert quiet_notes(fits, WPS, 5.0) == []
