"""Turn the agent's decisions into the units the renderer stitches. Pure: no I/O, no ffmpeg.

The agent's proposal is the stitching contract. The video editor's entries say which source spans
play, at what speed, and for which script block; the transcript agent's drops say which spoken
spans go. Code only applies those decisions to both tracks the same way:

- Original voice: every kept source span is cut from the picture *and* the audio at the same
  times, so voice and picture stay in sync by construction. Drops come out of both tracks.
- AI voice: each script block's narration clip plays over that block's kept entries. The picture
  is trimmed (never below ``min_dur`` or past a ``must_keep`` span), extended into source of its
  own segments that nothing else claims, slowed, and only then holds its last frame; the clip is
  padded with silence when the picture is longer. Every block starts with its own picture.

Cut points snap to the mezzanine's frame grid so the audio is cut where a frame starts.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import Drop, EDLEntry, Proposal, SegContext, Segment, Span, timeline_duration
from app.runs.checks import MAX_SPEED
from app.runs.packet import context_idle

# Narration is slowed at most this far (picture at 0.85x) before the last piece holds a frame.
MIN_SPEED = 0.85

AudioSource = Literal["source", "clip", "silence"]


@dataclass(frozen=True)
class Piece:
    """One source span of the picture, played at ``speed``, then holding its last frame."""

    src: Span
    speed: float = 1.0
    freeze_s: float = 0.0

    @property
    def seconds(self) -> float:
        return timeline_duration(self.src, self.speed, self.freeze_s)


@dataclass(frozen=True)
class Unit:
    """Picture pieces and the one sound that plays with them, for exactly ``seconds``.

    ``source``: the recording's own audio over the same span (one piece, same speed).
    ``clip``: the narration clip of ``block_id``. ``silence``: nothing spoken.
    """

    pieces: list[Piece]
    audio: AudioSource
    block_id: str | None = None

    @property
    def seconds(self) -> float:
        return sum(piece.seconds for piece in self.pieces)


def original_units(entries: Sequence[EDLEntry], drops: Sequence[Drop], fps: float) -> list[Unit]:
    """Kept spans minus the drops, each cut from picture and audio together at the entry's speed."""
    units: list[Unit] = []
    for entry in sorted(entries, key=lambda e: e.src[0]):
        if entry.action == "cut":
            continue
        speed = entry.speed if entry.speed > 0 else 1.0
        for span in _minus(entry.src, [drop.span for drop in drops]):
            snapped = _snap(span, fps)
            if snapped is not None:
                units.append(Unit(pieces=[Piece(src=snapped, speed=speed)], audio="source"))
    return units


def narrated_units(
    entries: Sequence[EDLEntry],
    contexts: Sequence[SegContext],
    clip_seconds: Mapping[str, float],
    fps: float,
    *,
    bounds: Mapping[str, Span],
    drops: Sequence[Drop],
) -> list[Unit]:
    """One unit per narrated block (its clip over its fitted entries); silence under the rest.

    ``bounds`` (segment id -> source span) and ``drops`` say where a short picture may grow: only
    inside its own segment, never into another entry (kept or cut), a drop, or an idle segment.
    """
    by_seg = {ctx.seg_id: ctx for ctx in contexts}
    claimed = [entry.src for entry in entries] + [drop.span for drop in drops]
    kept = [entry for entry in sorted(entries, key=lambda e: e.src[0]) if entry.action != "cut"]
    units: list[Unit] = []
    index = 0
    while index < len(kept):
        block_id = kept[index].block_id
        group = [kept[index]]
        index += 1
        while index < len(kept) and block_id is not None and kept[index].block_id == block_id:
            group.append(kept[index])
            index += 1
        clip = clip_seconds.get(block_id) if block_id is not None else None
        if clip is None or clip <= 0:
            units.append(Unit(pieces=_pieces(group, fps), audio="silence"))
            continue
        fitted = _fit_group(group, by_seg, clip, bounds, claimed)
        units.append(Unit(pieces=_pieces(fitted, fps), audio="clip", block_id=block_id))
    return units


def _fit_group(
    group: list[EDLEntry],
    by_seg: Mapping[str, SegContext],
    clip: float,
    bounds: Mapping[str, Span] | None = None,
    claimed: Sequence[Span] = (),
) -> list[EDLEntry]:
    """Share the clip's length across the block's entries by span, then fit each to its share."""
    total = sum(entry.src[1] - entry.src[0] for entry in group)
    if total <= 0:
        return group
    fitted = [
        _fit(entry, by_seg.get(entry.seg_id), clip * (entry.src[1] - entry.src[0]) / total) for entry in group
    ]
    if bounds:
        fitted = _extend(group, fitted, by_seg, clip, bounds, claimed)
    # Narration is never sped up or cut: if the picture still runs short, slow every piece evenly
    # down to MIN_SPEED, then hold the last frame for whatever slowing cannot cover.
    picture = sum(timeline_duration(e.src, e.speed, e.freeze_s) for e in fitted)
    if 0 < picture < clip:
        speed = max(picture / clip, MIN_SPEED)
        fitted = [e.model_copy(update={"speed": speed}) for e in fitted]
        shortfall = clip - picture / speed
        if shortfall > 1e-9:
            last = fitted[-1]
            fitted[-1] = last.model_copy(update={"freeze_s": last.freeze_s + shortfall})
    elif picture <= 0:
        last = fitted[-1]
        fitted[-1] = last.model_copy(update={"freeze_s": last.freeze_s + clip})
    return fitted


def _extend(
    original: Sequence[EDLEntry],
    fitted: list[EDLEntry],
    by_seg: Mapping[str, SegContext],
    clip: float,
    bounds: Mapping[str, Span],
    claimed: Sequence[Span],
) -> list[EDLEntry]:
    """Grow a short picture into unclaimed source of its own segments: last entry first, tail then head.

    A trim only shrinks, so the source an entry gave up stays its own; everything another entry
    (kept or cut) or a drop covers is someone else's decision. Idle segments never pad narration:
    a still screen under speech is a freeze by another name.
    """
    deficit = clip - sum(e.src[1] - e.src[0] for e in fitted)
    if deficit <= 1e-9:
        return fitted
    grown = list(fitted)
    for index in reversed(range(len(grown))):
        entry, mine = grown[index], original[index].src
        ctx, bound = by_seg.get(entry.seg_id), bounds.get(entry.seg_id)
        if ctx is None or bound is None or context_idle(ctx):
            continue
        others = [span for span in claimed if span != mine]
        start, end = entry.src
        tail = min([bound[1]] + [s for s, _ in others if s >= end - 1e-9])
        add = max(0.0, min(deficit, tail - end))
        end, deficit = end + add, deficit - add
        head = max([bound[0]] + [e for _, e in others if e <= start + 1e-9])
        add = max(0.0, min(deficit, start - head))
        start, deficit = start - add, deficit - add
        grown[index] = entry.model_copy(update={"src": (start, end)})
        if deficit <= 1e-9:
            break
    return grown


def _fit(entry: EDLEntry, ctx: SegContext | None, target: float) -> EDLEntry:
    """Trim a cuttable span toward its share of the narration, never below min_dur or must_keep."""
    start, end = entry.src
    span = end - start
    if ctx is not None and ctx.cuttable and span > target:
        keep_to = max(
            (k_end for k_start, k_end in ctx.must_keep if k_start < end and k_end > start), default=start
        )
        end = min(end, max(start + max(ctx.min_dur, target), keep_to))
    return entry.model_copy(update={"src": (start, end), "speed": 1.0, "freeze_s": 0.0, "action": "keep"})


def _pieces(entries: Sequence[EDLEntry], fps: float) -> list[Piece]:
    pieces: list[Piece] = []
    for entry in entries:
        snapped = _snap(entry.src, fps)
        speed = min(entry.speed, MAX_SPEED) if entry.speed > 0 else 1.0
        if snapped is not None:
            pieces.append(Piece(src=snapped, speed=speed, freeze_s=max(entry.freeze_s, 0.0)))
        elif entry.freeze_s > 0 and pieces:
            last = pieces[-1]
            pieces[-1] = Piece(src=last.src, speed=last.speed, freeze_s=last.freeze_s + entry.freeze_s)
    return pieces


def _minus(span: Span, holes: Sequence[Span]) -> list[Span]:
    pieces: list[Span] = [span]
    for hole_start, hole_end in sorted(holes):
        nxt: list[Span] = []
        for left, right in pieces:
            if hole_end <= left or hole_start >= right:
                nxt.append((left, right))
                continue
            if hole_start > left:
                nxt.append((left, hole_start))
            if hole_end < right:
                nxt.append((hole_end, right))
        pieces = nxt
    return pieces


def _snap(span: Span, fps: float) -> Span | None:
    """Round both ends to whole frames; a span shorter than one frame plays nothing."""
    if fps <= 0:
        return span if span[1] > span[0] else None
    start = round(span[0] * fps) / fps
    end = round(span[1] * fps) / fps
    return (start, end) if end - start >= 1 / fps - 1e-9 else None


def plan_render(
    proposal: Proposal,
    *,
    voice: VoiceMode,
    fps: float,
    segments: Sequence[Segment],
    clip_seconds: Mapping[str, float] | None = None,
) -> list[Unit]:
    """The units to stitch: the agent's kept spans paired with the sound that plays over them."""
    entries = proposal.edit_plan.entries
    if voice == "ai":
        # measured clip lengths where they exist, the script's estimate for clips still to come
        clips = {block.block_id: block.est_dur for block in proposal.script.blocks} | dict(clip_seconds or {})
        bounds = {seg.seg_id: (seg.start, seg.end) for seg in segments}
        return narrated_units(
            entries, proposal.seg_contexts, clips, fps, bounds=bounds, drops=proposal.transcript_ctx.drops
        )
    return original_units(entries, proposal.transcript_ctx.drops, fps)
