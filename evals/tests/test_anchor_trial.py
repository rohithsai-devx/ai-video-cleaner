"""Pure parts of the line-anchored narration trial (no network, no ffmpeg)."""

import pytest
from anchor_trial import changes_from_gray, groups_of, long_holds, owner_segment, plan_units, win_bar

from app.contracts.pipeline import EDLEntry
from app.runs.anchoring import BlockPlacement
from app.runs.timeline import Piece, Unit


def _entry(seg_id: str, start: float, end: float, block: str | None, action: str = "keep") -> EDLEntry:
    return EDLEntry(seg_id=seg_id, src=(start, end), action=action, block_id=block, reasoning="")  # type: ignore[arg-type]


def test_changes_are_the_mean_absolute_difference_to_the_previous_sample() -> None:
    raw = bytes([0, 0, 0, 0]) + bytes([255, 255, 0, 0]) + bytes([255, 255, 0, 0])
    assert changes_from_gray(raw, 2, 2) == [(0.0, 0.0), (1.0, 0.5), (2.0, 0.0)]


def test_groups_match_how_the_timeline_groups_blocks() -> None:
    entries = [
        _entry("s1", 0, 2, "b1"),
        _entry("s1", 2, 3, None, action="cut"),
        _entry("s1", 3, 5, "b1"),
        _entry("s2", 5, 8, None),
        _entry("s2", 8, 9, "b2"),
    ]
    groups = groups_of(entries)
    assert [[e.src for e in g] for g in groups] == [[(0, 2), (3, 5)], [(5, 8)], [(8, 9)]]


def test_plan_units_swaps_only_placed_blocks() -> None:
    entries = [_entry("s1", 0, 4, "b1"), _entry("s2", 4, 8, "b2")]
    today = [
        Unit(pieces=[Piece(src=(0.0, 4.0))], audio="clip", block_id="b1"),
        Unit(pieces=[Piece(src=(4.0, 8.0))], audio="clip", block_id="b2"),
    ]
    lines = [
        Unit(pieces=[Piece(src=(4.0, 6.0))], audio="clip", block_id="b2#0"),
        Unit(pieces=[Piece(src=(6.0, 8.0))], audio="clip", block_id="b2#1"),
    ]
    out = plan_units(today, groups_of(entries), {"b2": BlockPlacement(units=lines, lines=[])})
    assert [u.block_id for u in out] == ["b1", "b2#0", "b2#1"]
    with pytest.raises(ValueError):
        plan_units(today[:1], groups_of(entries), {})


def test_owner_segment_takes_the_entry_showing_the_time() -> None:
    group = [_entry("s1", 0, 4, "b1"), _entry("s2", 4, 8, "b1")]
    assert owner_segment(group, 4.0) == "s2"
    assert owner_segment(group, 8.004) == "s2"  # rounding past the end goes to the nearest entry


def test_long_holds_lists_units_holding_past_max_hold() -> None:
    units = [
        Unit(pieces=[Piece(src=(0.0, 1.0), freeze_s=0.5)], audio="clip", block_id="a"),
        Unit(pieces=[Piece(src=(1.0, 2.0), freeze_s=1.6)], audio="clip", block_id="b"),
    ]
    assert long_holds(units) == [1.6]


def _row(sp: float, ahead: int, miss: float | None, holds: list[float], total: float) -> dict[str, object]:
    return {"strict_precision": sp, "ahead": ahead, "mean_miss": miss, "long_holds": holds, "total_s": total}


def test_win_bar_passes_only_when_every_condition_holds() -> None:
    base = [_row(0.50, 4, 2.5, [1.5], 100.0), _row(0.40, 2, 3.0, [], 50.0)]
    good = [_row(0.65, 2, 1.2, [1.4], 105.0), _row(0.50, 1, 1.0, [], 55.0)]
    rows = win_bar(base, good)
    assert [r["passed"] for r in rows] == [True, True, True, True, True, None]
    bad = [_row(0.55, 4, 1.6, [1.5, 1.2], 120.0), _row(0.40, 2, 1.0, [], 50.0)]
    rows = win_bar(base, bad)
    assert [r["passed"] for r in rows] == [False, False, False, False, False, None]
