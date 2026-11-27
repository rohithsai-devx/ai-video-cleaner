"""AI-voice fitting keeps the editor's speed, trims a span's start, and reports a block's picture range.

``min_dur`` is played seconds: at 1.5x a segment with ``min_dur`` 10 keeps 15 source seconds.
"""

import pytest

from app.contracts.pipeline import Drop, EDLEntry, SegContext, Span
from app.runs.timeline import MIN_SPEED, narrated_units, picture_range


def _ctx(
    *,
    seg_id: str = "s",
    cuttable: bool = True,
    min_dur: float = 0.0,
    max_speed: float = 2.0,
    must_keep: list[tuple[float, float]] | None = None,
) -> SegContext:
    return SegContext(
        seg_id=seg_id,
        label=seg_id,
        reasoning="",
        cuttable=cuttable,
        min_dur=min_dur,
        max_dur=100.0,
        max_speed=max_speed,
        must_keep=must_keep or [],
        by="vlm",
        idle=False,
    )


def _entry(
    start: float,
    end: float,
    *,
    speed: float = 1.0,
    block_id: str | None = "b",
    seg_id: str = "s",
    cut: bool = False,
) -> EDLEntry:
    action = "cut" if cut else ("speed" if speed != 1.0 else "keep")
    return EDLEntry(
        seg_id=seg_id, src=(start, end), action=action, speed=speed, block_id=block_id, reasoning="r"
    )


def _pieces(
    entries: list[EDLEntry], ctxs: list[SegContext], clip: float, *, bounds: dict[str, Span] | None = None
) -> list[tuple[Span, float, float]]:
    units = narrated_units(entries, ctxs, {"b": clip}, 0, bounds=bounds or {}, drops=[])
    [unit] = [u for u in units if u.block_id == "b"]
    return [(p.src, round(p.speed, 4), round(p.freeze_s, 4)) for p in unit.pieces]


def test_the_editors_speed_plays_and_min_dur_is_played_seconds() -> None:
    # capcut-90 block_05: 60–75 s at 1.5x, must_keep at the end, min_dur 10 → 10 s of picture, not 15.
    ctx = _ctx(min_dur=10.0, max_speed=1.5, must_keep=[(72.0, 75.0)])
    assert _pieces([_entry(60.0, 75.0, speed=1.5)], [ctx], 5.6) == [((60.0, 75.0), 1.5, 0.0)]


def test_min_dur_keeps_speed_times_min_dur_source_seconds() -> None:
    ctx = _ctx(min_dur=4.0)
    assert _pieces([_entry(0.0, 20.0, speed=2.0)], [ctx], 1.0) == [((0.0, 8.0), 2.0, 0.0)]


def test_speed_is_capped_by_the_segment_and_max_speed() -> None:
    ctx = _ctx(cuttable=False, max_speed=1.25)
    assert _pieces([_entry(0.0, 5.0, speed=1.8)], [ctx], 4.0) == [((0.0, 5.0), 1.25, 0.0)]
    loose = _ctx(cuttable=False, max_speed=3.0)
    assert _pieces([_entry(0.0, 6.0, speed=2.5)], [loose], 3.0) == [((0.0, 6.0), 2.0, 0.0)]


def test_the_start_is_trimmed_when_no_must_keep_covers_it() -> None:
    ctx = _ctx(must_keep=[(8.0, 10.0)])
    assert _pieces([_entry(0.0, 10.0)], [ctx], 3.0) == [((7.0, 10.0), 1.0, 0.0)]
    # a must_keep reaching back to 2 s stops the start trim there
    held = _ctx(must_keep=[(2.0, 3.0), (8.0, 10.0)])
    assert _pieces([_entry(0.0, 10.0)], [held], 3.0) == [((2.0, 10.0), 1.0, 0.0)]


def test_a_short_sped_picture_slows_from_the_editors_speed_before_holding() -> None:
    ctx = _ctx(cuttable=False)
    # 0–4 s at 2x plays 2 s; a 4 s clip slows it to 1x, no hold
    assert _pieces([_entry(0.0, 4.0, speed=2.0)], [ctx], 4.0) == [((0.0, 4.0), 1.0, 0.0)]
    # a 6 s clip slows it to MIN_SPEED, then holds the rest
    [(_, speed, hold)] = _pieces([_entry(0.0, 4.0, speed=2.0)], [ctx], 6.0)
    assert speed == pytest.approx(MIN_SPEED) and hold == pytest.approx(6 - 4 / MIN_SPEED, abs=1e-4)


def test_slowing_floors_one_piece_and_slows_the_other_further() -> None:
    a, b = _ctx(seg_id="a", cuttable=False), _ctx(seg_id="b2", cuttable=False)
    entries = [_entry(0.0, 2.0, seg_id="a"), _entry(2.0, 6.0, speed=2.0, seg_id="b2")]
    # picture 2 + 2 = 4 s; a 5.5 s clip: one factor would take piece one below MIN_SPEED
    pieces = _pieces(entries, [a, b], 5.5)
    assert pieces[0][1] == pytest.approx(MIN_SPEED) and pieces[1][2] == 0.0
    played = 2.0 / pieces[0][1] + 4.0 / pieces[1][1]
    assert played == pytest.approx(5.5, abs=1e-3)


def test_extension_grows_source_at_the_entrys_speed() -> None:
    ctx = _ctx(cuttable=False)
    pieces = _pieces([_entry(0.0, 4.0, speed=2.0)], [ctx], 3.0, bounds={"s": (0.0, 10.0)})
    assert pieces == [((0.0, 6.0), 2.0, 0.0)]  # 1 s missing at 2x = 2 source seconds


def test_picture_range_is_min_after_trims_and_speed_max_at_min_speed_with_extension() -> None:
    ctx = _ctx(min_dur=2.0, must_keep=[(5.0, 6.0)])
    entries = [_entry(0.0, 8.0, speed=2.0), _entry(8.0, 9.0, block_id=None, cut=True)]
    bounds = {"s": (0.0, 12.0)}
    low, high = picture_range(
        "b", entries, [ctx], bounds=bounds, drops=[Drop(span=(11.0, 12.0), kind="retake", reason="r")]
    )
    # min: 4 source seconds (2 played) covering the must_keep → 2.0 s; max: 0–8 s (the cut and the
    # drop claim the rest) at MIN_SPEED
    assert low == pytest.approx(2.0)
    assert high == pytest.approx(8.0 / MIN_SPEED)
    assert picture_range("missing", entries, [ctx], bounds=bounds, drops=[]) == (0.0, 0.0)


def test_picture_range_matches_what_narration_plays_at_its_ends() -> None:
    ctx = _ctx(min_dur=1.0, max_speed=1.5)
    entries = [_entry(2.0, 8.0, speed=1.5)]
    bounds = {"s": (0.0, 10.0)}
    low, high = picture_range("b", entries, [ctx], bounds=bounds, drops=[])
    assert low == pytest.approx(1.0) and high == pytest.approx(10.0 / MIN_SPEED)
    # a clip at either end plays without a hold or trailing silence
    for clip in (low, high):
        [unit] = narrated_units(entries, [ctx], {"b": clip}, 0, bounds=bounds, drops=[])
        assert unit.seconds == pytest.approx(clip) and unit.pieces[-1].freeze_s == pytest.approx(
            0.0, abs=1e-9
        )


def test_an_editor_speed_below_min_speed_plays_at_min_speed() -> None:
    ctx = _ctx(cuttable=False)
    [(_, speed, _)] = _pieces([_entry(0.0, 4.0, speed=0.5)], [ctx], 1.0)
    assert speed == pytest.approx(MIN_SPEED)


def test_the_clip_is_shared_by_played_seconds_across_mixed_speeds() -> None:
    a, b = _ctx(seg_id="a"), _ctx(seg_id="b2")
    entries = [_entry(0.0, 6.0, speed=2.0, seg_id="a"), _entry(6.0, 9.0, seg_id="b2")]
    # both play 3 s; a 3 s clip gives each 1.5 s: 3 source seconds at 2x, 1.5 at 1x
    pieces = _pieces(entries, [a, b], 3.0)
    assert [p[0] for p in pieces] == [(0.0, 3.0), (6.0, 7.5)]
