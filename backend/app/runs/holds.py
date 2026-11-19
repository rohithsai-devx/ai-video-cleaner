"""Frozen-frame arithmetic for AI-voice renders. Pure: no I/O.

A unit holds when its narration clip outlasts its picture even after trimming and slowing. This
finds those units and how much of the block's own picture the plan cut that could cover the gap.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from app.contracts.pipeline import EDLEntry, SegContext, Segment
from app.runs.timeline import Unit

MAX_HOLD_S = 1.0


@dataclass(frozen=True)
class Hold:
    block_id: str
    seg_ids: list[str]
    hold_s: float  # frozen seconds in this unit
    spare_s: float  # picture of this block's segments the plan cut, within max_dur


def long_holds(
    units: Sequence[Unit],
    entries: Sequence[EDLEntry],
    contexts: Sequence[SegContext],
    segments: Sequence[Segment],
) -> list[Hold]:
    """Units holding more than MAX_HOLD_S, each with the picture that could cover the gap."""
    by_ctx = {ctx.seg_id: ctx for ctx in contexts}
    by_seg = {seg.seg_id: seg for seg in segments}
    holds: list[Hold] = []
    for unit in units:
        if unit.audio != "clip" or unit.block_id is None:
            continue
        hold_s = sum(piece.freeze_s for piece in unit.pieces)
        if hold_s <= MAX_HOLD_S + 1e-9:
            continue
        own = [e for e in entries if e.block_id == unit.block_id]
        seg_ids = list(dict.fromkeys(e.seg_id for e in own))
        spare = 0.0
        for seg_id in seg_ids:
            seg, ctx = by_seg.get(seg_id), by_ctx.get(seg_id)
            if seg is None or ctx is None:
                continue
            kept = sum(e.src[1] - e.src[0] for e in own if e.seg_id == seg_id and e.action != "cut")
            cut = max(0.0, (seg.end - seg.start) - kept)
            spare += min(cut, max(0.0, ctx.max_dur - kept))
        holds.append(Hold(block_id=unit.block_id, seg_ids=seg_ids, hold_s=hold_s, spare_s=spare))
    return holds
