"""Worked examples for fitting narration to picture. Expected values are literals."""

import pytest

from app.contracts.pipeline import EDLEntry, SegContext
from app.runs.timeline import MIN_SPEED, narrated_units, original_units


def _ctx(seg_id: str = "s1", **kw: object) -> SegContext:
    data: dict[str, object] = {
        "seg_id": seg_id, "label": "x", "reasoning": "r", "cuttable": True,
        "min_dur": 1.0, "max_dur": 10.0, "max_speed": 2.0, "by": "code",
    }  # fmt: skip
    return SegContext(**(data | kw))  # type: ignore[arg-type]


def _entry(src: tuple[float, float], seg_id: str = "s1", **kw: object) -> EDLEntry:
    data: dict[str, object] = {
        "seg_id": seg_id, "src": src, "action": "keep", "block_id": "b1", "reasoning": "r",
    }  # fmt: skip
    return EDLEntry(**(data | kw))  # type: ignore[arg-type]


def test_b1_clip_longer_than_picture_slows_then_holds() -> None:
    (unit,) = narrated_units([_entry((0.0, 4.0))], [_ctx()], {"b1": 6.0}, 0.0)
    piece = unit.pieces[0]
    assert piece.speed == pytest.approx(MIN_SPEED)
    assert piece.freeze_s == pytest.approx(6.0 - 4.0 / 0.85)
    assert unit.seconds == pytest.approx(6.0)


def test_b1_small_gap_is_covered_by_slowing_alone() -> None:
    (unit,) = narrated_units([_entry((0.0, 4.0))], [_ctx()], {"b1": 4.4}, 0.0)
    assert unit.pieces[0].speed == pytest.approx(4.0 / 4.4)
    assert unit.pieces[0].freeze_s == pytest.approx(0.0)


def test_b1_every_piece_is_slowed_evenly() -> None:
    entries = [_entry((0.0, 2.0)), _entry((2.0, 4.0), seg_id="s2")]
    (unit,) = narrated_units(entries, [_ctx(), _ctx("s2")], {"b1": 6.0}, 0.0)
    assert [p.speed for p in unit.pieces] == [pytest.approx(MIN_SPEED)] * 2
    assert unit.seconds == pytest.approx(6.0)


def test_b2_picture_longer_than_clip_is_trimmed() -> None:
    (unit,) = narrated_units([_entry((0.0, 8.0))], [_ctx()], {"b1": 3.0}, 0.0)
    assert unit.pieces[0].src == (0.0, 3.0)
    assert unit.pieces[0].speed == 1.0
    assert unit.pieces[0].freeze_s == 0.0


def test_b5_original_voice_units_unchanged() -> None:
    (unit,) = original_units([_entry((0.0, 4.0), speed=1.5)], [], 0.0)
    assert unit.audio == "source"
    assert unit.pieces[0].speed == 1.5
    assert unit.pieces[0].freeze_s == 0.0
