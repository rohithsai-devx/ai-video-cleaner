"""Worked examples for long_holds. Expected values are literals."""

from app.contracts.pipeline import EDLEntry, SegContext, Segment
from app.runs.holds import Hold, long_holds
from app.runs.timeline import Piece, Unit


def _ctx(seg_id: str, max_dur: float = 10.0, *, idle: bool = False) -> SegContext:
    return SegContext(
        seg_id=seg_id, label="x", reasoning="r", cuttable=True,
        min_dur=1.0, max_dur=max_dur, max_speed=2.0, by="vlm", idle=idle,
    )  # fmt: skip


def _seg(seg_id: str, start: float, end: float) -> Segment:
    return Segment(seg_id=seg_id, start=start, end=end, frame_ids=[], active=True)


def _entry(seg_id: str, src: tuple[float, float], block_id: str) -> EDLEntry:
    return EDLEntry(seg_id=seg_id, src=src, action="keep", block_id=block_id, reasoning="r")


def _unit(block_id: str, freeze_s: float) -> Unit:
    return Unit(pieces=[Piece(src=(0.0, 2.0), freeze_s=freeze_s)], audio="clip", block_id=block_id)


def test_b3_nothing_at_or_under_the_limit() -> None:
    units = [_unit("b1", 1.0), _unit("b2", 0.0)]
    assert long_holds(units, [], [], []) == []


def test_b3_one_hold_per_long_unit() -> None:
    units = [_unit("b1", 1.5), _unit("b2", 0.5), _unit("b3", 2.0)]
    assert [h.block_id for h in long_holds(units, [], [], [])] == ["b1", "b3"]


def _cut(seg_id: str, src: tuple[float, float]) -> EDLEntry:
    return EDLEntry(seg_id=seg_id, src=src, action="cut", reasoning="r")


def test_b4_spare_is_what_the_plans_cut_entries_hold_back() -> None:
    entries = [_entry("s1", (0.0, 2.0), "b1"), _cut("s1", (2.0, 7.0))]
    (hold,) = long_holds([_unit("b1", 2.0)], entries, [_ctx("s1")], [_seg("s1", 0.0, 10.0)])
    assert hold == Hold(block_id="b1", seg_ids=["s1"], hold_s=2.0, spare_s=5.0)


def test_b4_trimmed_source_without_a_cut_entry_is_not_spare() -> None:
    # The timeline already extends into it, so a hold that remains is the writer's.
    entries = [_entry("s1", (0.0, 2.0), "b1")]
    (hold,) = long_holds([_unit("b1", 2.0)], entries, [_ctx("s1")], [_seg("s1", 0.0, 3.0)])
    assert hold.spare_s == 0.0


def test_b4_idle_segments_are_never_spare() -> None:
    entries = [_entry("s1", (0.0, 2.0), "b1"), _cut("s1", (2.0, 7.0))]
    (hold,) = long_holds([_unit("b1", 2.0)], entries, [_ctx("s1", idle=True)], [_seg("s1", 0.0, 10.0)])
    assert hold.spare_s == 0.0


def test_b4_other_blocks_segments_never_count() -> None:
    entries = [_entry("s1", (0.0, 2.0), "b1"), _entry("s2", (10.0, 11.0), "b2")]
    contexts = [_ctx("s1"), _ctx("s2")]
    segments = [_seg("s1", 0.0, 2.0), _seg("s2", 10.0, 20.0)]
    (hold,) = long_holds([_unit("b1", 2.0)], entries, contexts, segments)
    assert hold.spare_s == 0.0
    assert hold.seg_ids == ["s1"]
