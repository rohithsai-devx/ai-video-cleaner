"""Worked examples for fitting narration to picture. Expected values are literals."""

import pytest

from app.contracts.pipeline import Drop, EDLEntry, SegContext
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
    (unit,) = narrated_units([_entry((0.0, 4.0))], [_ctx()], {"b1": 6.0}, 0.0, bounds={}, drops=[])
    piece = unit.pieces[0]
    assert piece.speed == pytest.approx(MIN_SPEED)
    assert piece.freeze_s == pytest.approx(6.0 - 4.0 / 0.85)
    assert unit.seconds == pytest.approx(6.0)


def test_b1_small_gap_is_covered_by_slowing_alone() -> None:
    (unit,) = narrated_units([_entry((0.0, 4.0))], [_ctx()], {"b1": 4.4}, 0.0, bounds={}, drops=[])
    assert unit.pieces[0].speed == pytest.approx(4.0 / 4.4)
    assert unit.pieces[0].freeze_s == pytest.approx(0.0)


def test_b1_every_piece_is_slowed_evenly() -> None:
    entries = [_entry((0.0, 2.0)), _entry((2.0, 4.0), seg_id="s2")]
    (unit,) = narrated_units(entries, [_ctx(), _ctx("s2")], {"b1": 6.0}, 0.0, bounds={}, drops=[])
    assert [p.speed for p in unit.pieces] == [pytest.approx(MIN_SPEED)] * 2
    assert unit.seconds == pytest.approx(6.0)


def test_b2_picture_longer_than_clip_is_trimmed() -> None:
    (unit,) = narrated_units([_entry((0.0, 8.0))], [_ctx()], {"b1": 3.0}, 0.0, bounds={}, drops=[])
    assert unit.pieces[0].src == (0.0, 3.0)
    assert unit.pieces[0].speed == 1.0
    assert unit.pieces[0].freeze_s == 0.0


def test_b5_original_voice_units_unchanged() -> None:
    (unit,) = original_units([_entry((0.0, 4.0), speed=1.5)], [], 0.0)
    assert unit.audio == "source"
    assert unit.pieces[0].speed == 1.5
    assert unit.pieces[0].freeze_s == 0.0


# Lane T: before slowing or holding, a short picture grows into unclaimed source of its own segment.
_ACTIVE = {"by": "vlm", "idle": False}


def test_t1_short_picture_extends_into_its_own_segment() -> None:
    (unit,) = narrated_units(
        [_entry((0.0, 2.0))], [_ctx(**_ACTIVE)], {"b1": 5.0}, 0.0, bounds={"s1": (0.0, 10.0)}, drops=[]
    )
    assert [(p.src, p.speed, p.freeze_s) for p in unit.pieces] == [((0.0, 5.0), 1.0, 0.0)]


def test_t2_an_explicit_cut_blocks_the_extension_so_it_slows_then_holds() -> None:
    entries = [_entry((0.0, 2.0)), _entry((2.0, 10.0), action="cut", block_id=None)]
    (unit,) = narrated_units(
        entries, [_ctx(**_ACTIVE)], {"b1": 5.0}, 0.0, bounds={"s1": (0.0, 10.0)}, drops=[]
    )
    (piece,) = unit.pieces
    assert piece.src == (0.0, 2.0)
    assert piece.speed == pytest.approx(MIN_SPEED)
    assert piece.freeze_s == pytest.approx(2.647, abs=1e-3)


def test_t3_idle_segments_and_drops_are_never_used() -> None:
    idle = narrated_units(
        [_entry((0.0, 2.0))],
        [_ctx(by="vlm", idle=True)],
        {"b1": 5.0},
        0.0,
        bounds={"s1": (0.0, 10.0)},
        drops=[],
    )
    assert idle[0].pieces[0].src == (0.0, 2.0)
    drop = Drop(span=(3.0, 4.0), kind="retake", reason="r")
    (unit,) = narrated_units(
        [_entry((0.0, 2.0))], [_ctx(**_ACTIVE)], {"b1": 5.0}, 0.0, bounds={"s1": (0.0, 10.0)}, drops=[drop]
    )
    # The tail stops at the drop (3 s); the rest is covered by slowing and a hold.
    assert unit.pieces[0].src == (0.0, 3.0)


def test_t1_extension_never_crosses_another_blocks_picture() -> None:
    entries = [_entry((0.0, 2.0)), _entry((3.0, 6.0), block_id="b2")]
    units = narrated_units(
        entries, [_ctx(**_ACTIVE)], {"b1": 5.0, "b2": 3.0}, 0.0, bounds={"s1": (0.0, 10.0)}, drops=[]
    )
    assert units[0].pieces[0].src == (0.0, 3.0)
    assert units[1].pieces[0].src == (3.0, 6.0)
