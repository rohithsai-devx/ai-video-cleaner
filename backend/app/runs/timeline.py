"""Turn the agent's decisions into the units the renderer stitches. Pure: no I/O, no ffmpeg.

The agent's proposal is the stitching contract. The video editor's entries say which source spans
play, at what speed, and for which script block; the transcript agent's drops say which spoken
spans go. Code only applies those decisions to both tracks the same way:

- Original voice: every kept source span is cut from the picture *and* the audio at the same
  times, so voice and picture stay in sync by construction. Drops come out of both tracks.
- AI voice: each script block's narration clip plays over that block's kept entries, at the
  editor's speed (capped by the segment's ``max_speed`` and ``MAX_SPEED``). The picture is trimmed
  at its end, then its start (never below ``min_dur`` played seconds or past a ``must_keep``
  span), extended into source of its own segments that nothing else claims, slowed, and only then
  holds its last frame; the clip is padded with silence when the picture is longer. Every block
  starts with its own picture. ``picture_range`` gives the shortest and longest a block's
  picture can play.
- Anchored AI voice (``anchored_narration``): a block with lines plays one clip per line, each
  starting just after the moment it describes (``anchoring.place_block``). A block whose lines
  cannot be placed falls back to its one clip, as above.

Cut points snap to the mezzanine's frame grid so the audio is cut where a frame starts.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import (
    Drop,
    EDLEntry,
    Line,
    Proposal,
    Script,
    SegContext,
    Segment,
    Span,
    timeline_duration,
)
from app.runs.checks import MAX_SPEED, VOICE_WPS
from app.runs.packet import context_idle
from app.shared.config import get_settings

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
    ``clip``: the narration clip of ``block_id``, or of its line ``line`` when set, starting
    ``audio_offset`` seconds into the unit. ``silence``: nothing spoken.
    """

    pieces: list[Piece]
    audio: AudioSource
    block_id: str | None = None
    line: int | None = None  # anchored narration: the block's line this unit speaks
    audio_offset: float = 0.0  # silence before the clip starts (a line's lead-in)

    @property
    def seconds(self) -> float:
        return sum(piece.seconds for piece in self.pieces)

    @property
    def audio_key(self) -> str | None:
        """The clip this unit plays: the block's, or ``block_id#line`` for a line."""
        if self.block_id is None or self.line is None:
            return self.block_id
        return f"{self.block_id}#{self.line}"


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
    lines: Mapping[str, Sequence[Line]] | None = None,
) -> list[Unit]:
    """One unit per narrated block (its clip over its fitted entries); silence under the rest.

    ``bounds`` (segment id -> source span) and ``drops`` say where a short picture may grow: only
    inside its own segment, never into another entry (kept or cut), a drop, or an idle segment.
    ``lines`` (``voiced_lines``): blocks placed one unit per line, with each line's clip seconds in
    ``clip_seconds`` under ``block_id#k``. A block whose lines cannot be placed plays its one clip.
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
        if block_id is not None and lines and block_id in lines:
            placed = _placed(
                block_id, lines[block_id], group, entries, contexts, clip_seconds, fps, bounds, drops
            )
            if placed is not None:
                units.extend(placed)
                continue
        clip = clip_seconds.get(block_id) if block_id is not None else None
        if clip is None or clip <= 0:
            units.append(Unit(pieces=_pieces(group, fps), audio="silence"))
            continue
        fitted = _fit_group(group, by_seg, clip, bounds, claimed)
        units.append(Unit(pieces=_pieces(fitted, fps), audio="clip", block_id=block_id))
    return units


def _placed(
    block_id: str,
    lines: Sequence[Line],
    group: Sequence[EDLEntry],
    entries: Sequence[EDLEntry],
    contexts: Sequence[SegContext],
    clip_seconds: Mapping[str, float],
    fps: float,
    bounds: Mapping[str, Span],
    drops: Sequence[Drop],
) -> list[Unit] | None:
    """The block's per-line units, or None when its lines cannot be placed on this picture."""
    from app.runs.anchoring import line_key, place_block  # anchoring imports this module

    seconds = [clip_seconds.get(line_key(block_id, k)) for k in range(len(lines))]
    if any(s is None or s <= 0 for s in seconds):
        return None
    try:
        placed = place_block(
            lines,
            [float(s) for s in seconds if s is not None],
            block_id,
            group,
            contexts,
            fps,
            all_entries=entries,
            bounds=bounds,
            drops=drops,
        )
    except ValueError:
        return None
    return placed.units


def voiced_lines(
    script: Script, entries: Sequence[EDLEntry], *, anchored: bool | None = None
) -> dict[str, list[Line]]:
    """The blocks that speak one clip per line: anchored narration on, the block has lines, its kept
    picture is one run of entries (a block split by another block's picture keeps one clip), and
    its lines still place on that picture (a hand edit that cut a moment's picture keeps one clip).

    The single source for which clips a version needs: a block not listed here needs its own clip.
    """
    if anchored is None:
        anchored = get_settings().anchored_narration
    if not anchored:
        return {}
    from app.runs.anchoring import placeable  # anchoring imports this module

    runs: dict[str, int] = {}
    previous: str | None = None
    for entry in sorted(entries, key=lambda e: e.src[0]):
        if entry.action == "cut":
            continue
        if entry.block_id is not None and entry.block_id != previous:
            runs[entry.block_id] = runs.get(entry.block_id, 0) + 1
        previous = entry.block_id
    return {
        block.block_id: list(block.lines)
        for block in script.blocks
        if block.lines
        and runs.get(block.block_id) == 1
        and placeable(block.lines, [e for e in entries if e.block_id == block.block_id and e.action != "cut"])
    }


def clip_estimates(
    script: Script, lines: Mapping[str, Sequence[Line]], wps: float = VOICE_WPS
) -> dict[str, float]:
    """Seconds for clips not measured yet: each block's estimate, and each voiced line's words at ``wps``."""
    from app.runs.anchoring import estimate_s, line_key

    # A block with nothing to say has no clip (``voice_clips.speakable``): its picture plays silent.
    out = {block.block_id: block.est_dur if block.text.strip() else 0.0 for block in script.blocks}
    for block_id, block_lines in lines.items():
        for k, line in enumerate(block_lines):
            out[line_key(block_id, k)] = estimate_s(line.text, wps)
    return out


def narrate(
    script: Script,
    entries: Sequence[EDLEntry],
    contexts: Sequence[SegContext],
    clip_seconds: Mapping[str, float] | None,
    fps: float,
    *,
    bounds: Mapping[str, Span],
    drops: Sequence[Drop],
) -> tuple[dict[str, float], list[Unit]]:
    """The AI-voice units for a script: measured clips where they exist, estimates for the rest.

    Every reader of AI-voice timing goes through here (render, preview, checks, script lines), so
    they all see the same units. Returns the clip seconds used, by clip key, and the units.
    """
    lines = voiced_lines(script, entries)
    clips = clip_estimates(script, lines) | dict(clip_seconds or {})
    units = narrated_units(entries, contexts, clips, fps, bounds=bounds, drops=drops, lines=lines)
    return clips, units


def picture_range(
    block_id: str,
    entries: Sequence[EDLEntry],
    contexts: Sequence[SegContext],
    *,
    bounds: Mapping[str, Span],
    drops: Sequence[Drop],
) -> tuple[float, float]:
    """The played seconds a block's picture can span, as ``(min_s, max_s)``, before a frame holds.

    ``min_s``: each kept entry of the block trimmed as far as ``_fit`` may (never below
    ``min_dur`` or past a ``must_keep``) at its capped speed. ``max_s``: the untrimmed entries
    grown into all the unclaimed source ``_extend`` may use, played at ``MIN_SPEED``. A clip
    between the two plays without a held frame or trailing silence. The block's kept entries are
    taken as one group (a block split by another block's picture fits each run on its own).
    """
    by_seg = {ctx.seg_id: ctx for ctx in contexts}
    group = [
        e for e in sorted(entries, key=lambda e: e.src[0]) if e.action != "cut" and e.block_id == block_id
    ]
    if not group:
        return 0.0, 0.0
    shortest = [_fit(entry, by_seg.get(entry.seg_id), 0.0) for entry in group]
    min_s = sum(timeline_duration(e.src, e.speed) for e in shortest)
    claimed = [entry.src for entry in entries] + [drop.span for drop in drops]
    whole = [_fit(entry, by_seg.get(entry.seg_id), math.inf) for entry in group]
    grown = _extend(group, whole, by_seg, math.inf, bounds, claimed)
    max_s = sum(e.src[1] - e.src[0] for e in grown) / MIN_SPEED
    return min_s, max_s


def _fit_group(
    group: list[EDLEntry],
    by_seg: Mapping[str, SegContext],
    clip: float,
    bounds: Mapping[str, Span] | None = None,
    claimed: Sequence[Span] = (),
) -> list[EDLEntry]:
    """Share the clip's length across the block's entries by span, then fit each to its share."""
    played = [(e.src[1] - e.src[0]) / fit_speed(e, by_seg.get(e.seg_id)) for e in group]
    total = sum(played)
    if total <= 0:
        return group
    # each entry's share of the clip by the seconds it plays at its speed
    fitted = [
        _fit(entry, by_seg.get(entry.seg_id), clip * p / total)
        for entry, p in zip(group, played, strict=True)
    ]
    if bounds:
        fitted = _extend(group, fitted, by_seg, clip, bounds, claimed)
    # Narration is never sped up or cut: if the picture still runs short, slow the pieces evenly
    # (from the editor's speeds) down to MIN_SPEED, then hold the last frame for the rest.
    picture = sum(timeline_duration(e.src, e.speed, e.freeze_s) for e in fitted)
    if 0 < picture < clip:
        fitted = _slow(fitted, clip)
        shortfall = clip - sum(timeline_duration(e.src, e.speed, e.freeze_s) for e in fitted)
        if shortfall > 1e-9:
            last = fitted[-1]
            fitted[-1] = last.model_copy(update={"freeze_s": last.freeze_s + shortfall})
    elif picture <= 0:
        last = fitted[-1]
        fitted[-1] = last.model_copy(update={"freeze_s": last.freeze_s + clip})
    return fitted


def _slow(fitted: list[EDLEntry], clip: float) -> list[EDLEntry]:
    """Scale every speed by one factor so the picture plays ``clip`` seconds, none below MIN_SPEED.

    A piece that would fall below MIN_SPEED stays at it and the others slow further; once every
    piece is at MIN_SPEED the picture is as long as it gets and the caller holds a frame.
    """
    lengths = [e.src[1] - e.src[0] for e in fitted]
    floored: set[int] = set()
    factor = 1.0
    while True:
        fixed = sum(lengths[i] / MIN_SPEED for i in floored)
        free = sum(
            n / e.speed for i, (n, e) in enumerate(zip(lengths, fitted, strict=True)) if i not in floored
        )
        if free <= 1e-12 or clip - fixed <= 1e-12:
            break
        factor = min(1.0, free / (clip - fixed))
        low = {i for i, e in enumerate(fitted) if i not in floored and e.speed * factor < MIN_SPEED - 1e-12}
        if not low:
            break
        floored |= low
    speeds = [MIN_SPEED if i in floored else max(e.speed * factor, MIN_SPEED) for i, e in enumerate(fitted)]
    return [e.model_copy(update={"speed": s}) for e, s in zip(fitted, speeds, strict=True)]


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
    a still screen under speech is a freeze by another name. The deficit is in played seconds: an
    entry at 1.5x grows by 1.5 source seconds for each second missing.
    """
    deficit = clip - sum(timeline_duration(e.src, e.speed) for e in fitted)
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
        rate = entry.speed  # source seconds per played second
        tail = min([bound[1]] + [s for s, _ in others if s >= end - 1e-9])
        add = max(0.0, min(deficit * rate, tail - end))
        end, deficit = end + add, deficit - add / rate
        head = max([bound[0]] + [e for _, e in others if e <= start + 1e-9])
        add = max(0.0, min(deficit * rate, start - head))
        start, deficit = start - add, deficit - add / rate
        grown[index] = entry.model_copy(update={"src": (start, end)})
        if deficit <= 1e-9:
            break
    return grown


def fit_speed(entry: EDLEntry, ctx: SegContext | None) -> float:
    """The speed an AI-voice entry plays at: the editor's, capped by its segment's and MAX_SPEED, and
    never below MIN_SPEED (slowing further is the fitter's call, and it stops there too)."""
    speed = entry.speed if entry.speed > 0 else 1.0
    caps = [MAX_SPEED] + ([ctx.max_speed] if ctx is not None and ctx.max_speed > 0 else [])
    return max(MIN_SPEED, min([speed, *caps]))


def _fit(entry: EDLEntry, ctx: SegContext | None, target: float) -> EDLEntry:
    """Trim a cuttable span toward ``target`` played seconds, keeping the entry's capped speed.

    ``min_dur`` is played seconds (the analyst's "shortest the picture can play"), so at 1.5x the
    span keeps at least 1.5 x min_dur source seconds. The end is trimmed first, then the start;
    neither past a ``must_keep`` span.
    """
    start, end = entry.src
    speed = fit_speed(entry, ctx)
    need = target * speed  # source seconds
    if ctx is not None and ctx.cuttable and end - start > need:
        need = max(ctx.min_dur * speed, need)
        keeps = [(k0, k1) for k0, k1 in ctx.must_keep if k0 < end and k1 > start]
        keep_from = min((k0 for k0, _ in keeps), default=end)
        keep_to = max((k1 for _, k1 in keeps), default=start)
        end = min(end, max(start + need, keep_to))
        start = max(start, min(end - need, keep_from))
    return entry.model_copy(update={"src": (start, end), "speed": speed, "freeze_s": 0.0, "action": "keep"})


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
        bounds = {seg.seg_id: (seg.start, seg.end) for seg in segments}
        return narrate(
            proposal.script,
            entries,
            proposal.seg_contexts,
            clip_seconds,
            fps,
            bounds=bounds,
            drops=proposal.transcript_ctx.drops,
        )[1]
    return original_units(entries, proposal.transcript_ctx.drops, fps)
