"""Line-anchored AI narration: each line starts on the moment it describes. Pure: no I/O, no ffmpeg.

Phase A of ``.coding-powers/specs/line-anchored-narration.md``: only the tests and the offline trial
(``evals/anchor_trial.py``) import this module; no product path does yet.

- ``candidate_moments``: code finds *when* the picture changes inside a block's kept picture.
- ``validate_lines``: the writer's lines name offered moments, in order, within their word budgets.
- ``place_block``: one unit per line. Line *k* plays ``LEAD_S`` into the stretch that runs from its
  moment to the next used one. A short stretch slows, then holds the frame just before the next
  moment, so lag never carries over; a long one is shortened only where the analyst allows it.
- ``line_on_time``: every line starts just after its moment and no stretch holds past
  ``MAX_HOLD_S``; a failure is a "shorten line k" note for the writer.

Times are source seconds unless named ``*_out`` (seconds into the block's rendered picture).
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from app.contracts.pipeline import Drop, EDLEntry, SegContext, Segment, Span
from app.runs.checks import MAX_SPEED
from app.runs.holds import MAX_HOLD_S
from app.runs.packet import context_idle, is_idle
from app.runs.timeline import MIN_SPEED, Piece, Unit, narrated_units

LEAD_S = 0.3  # a line starts this long after its moment appears: the viewer sees, then hears
EVENT_CHANGE = 0.002  # sample-to-sample change (0..1) that makes a candidate; from the 4 build videos
EVENT_MERGE_S = 1.5  # candidates closer than this are one moment, at the earlier time
EVENT_MIN_GAP_S = 2.0  # at most one candidate per this much kept picture
MAX_SILENCE_S = 2.0  # picture a line may leave unspoken before its stretch is shortened
LATE_S = 1.0  # a line may start at most this long after its moment
_EPS = 1e-6


@dataclass(frozen=True)
class Line:
    """One spoken line. ``event_t`` is an offered moment, or None for an intro at the block start."""

    text: str
    event_t: float | None


@dataclass(frozen=True)
class LinePlacement:
    index: int  # position in the block's lines
    event_out: float  # when its moment appears, in seconds into the block's picture
    start: float  # when its audio starts speaking, same clock
    lead_s: float  # silence before the clip in its audio (0 for a block placed as today)
    clip_s: float
    picture_s: float  # the stretch's picture at normal speed, after any shortening
    hold_s: float  # frozen seconds at the end of its stretch


@dataclass(frozen=True)
class BlockPlacement:
    units: list[Unit]
    lines: list[LinePlacement]


@dataclass(frozen=True)
class _Candidate:
    t: float
    change: float
    mandatory: bool


# ---------- candidate moments ----------


def candidate_moments(
    changes: Sequence[tuple[float, float]],
    segments: Sequence[Segment],
    contexts: Sequence[SegContext],
    entries: Sequence[EDLEntry],
    drops: Sequence[Drop],
    *,
    threshold: float = EVENT_CHANGE,
) -> list[float]:
    """Source times a line could start on, for one block.

    ``changes``: ``(t, change)`` per 1 fps sample, the change from the previous sample (0..1).
    ``entries``: the block's kept entries plus any cut entries (cut picture never offers a moment).
    Each non-idle segment the block keeps offers its first kept instant; any other sample in kept,
    non-idle picture outside cuts and drops offers itself when its change reaches ``threshold``.
    """
    by_ctx = {ctx.seg_id: ctx for ctx in contexts}
    idle = {seg.seg_id for seg in segments if is_idle(seg, by_ctx.get(seg.seg_id))}
    kept = [e for e in entries if e.action != "cut" and e.seg_id not in idle]
    holes: list[Span] = [e.src for e in entries if e.action == "cut"] + [d.span for d in drops]
    holes += [(seg.start, seg.end) for seg in segments if seg.seg_id in idle]
    found: list[_Candidate] = []
    for seg in segments:
        starts = [max(e.src[0], seg.start) for e in kept if e.seg_id == seg.seg_id]
        if starts:
            found.append(_Candidate(round(min(starts), 2), math.inf, True))
    mandatory = {c.t for c in found}
    for t, change in changes:
        if change < threshold or round(t, 2) in mandatory:
            continue
        if _inside(t, [e.src for e in kept]) and not _inside(t, holes):
            found.append(_Candidate(round(t, 2), change, False))
    merged: list[_Candidate] = []
    for cand in sorted(found, key=lambda c: (c.t, not c.mandatory)):
        if merged and cand.t - merged[-1].t < EVENT_MERGE_S - _EPS:
            if cand.mandatory and merged[-1].mandatory:
                merged.append(cand)
            elif cand.mandatory:
                merged[-1] = cand
            continue
        merged.append(cand)
    picture = sum(e.src[1] - e.src[0] for e in kept)
    must = [c for c in merged if c.mandatory]
    cap = max(len(must), math.floor(picture / EVENT_MIN_GAP_S + _EPS))
    extra = sorted((c for c in merged if not c.mandatory), key=lambda c: (-c.change, c.t))
    return sorted(c.t for c in must + extra[: cap - len(must)])


def _inside(t: float, spans: Sequence[Span]) -> bool:
    return any(a - _EPS <= t < b - _EPS for a, b in spans)


# ---------- budgets and validation ----------


def kept_seconds(entries: Sequence[EDLEntry], start: float, end: float) -> float:
    """Kept picture (normal speed) between two source times."""
    return sum(max(0.0, min(e.src[1], end) - max(e.src[0], start)) for e in entries if e.action != "cut")


def word_budget(seconds: float, wps: float) -> int:
    """Words that fit in a stretch of this much picture after the lead-in."""
    return math.floor(max(0.0, seconds - LEAD_S) * wps + _EPS)


def _block_span(entries: Sequence[EDLEntry]) -> Span:
    kept = [e.src for e in entries if e.action != "cut"]
    return (min(a for a, _ in kept), max(b for _, b in kept))


def moment_budgets(times: Sequence[float], entries: Sequence[EDLEntry], wps: float) -> list[int]:
    """Per offered moment, the words that fit until the next offered moment (the last: block end)."""
    end = _block_span(entries)[1]
    bounds = [*times[1:], end]
    return [word_budget(kept_seconds(entries, t, nxt), wps) for t, nxt in zip(times, bounds, strict=True)]


def _fmt(t: float) -> str:
    text = f"{t:.2f}"
    return text[:-1] if text.endswith("0") else text


def validate_lines(
    lines: Sequence[Line], offered: Sequence[float], entries: Sequence[EDLEntry], wps: float
) -> list[str]:
    """Exact repair notes for the writer, or [] when the lines can be placed."""
    notes: list[str] = []
    start, end = _block_span(entries)
    offered_set = {round(t, 2) for t in offered}
    timed: list[tuple[int, float]] = []  # (line number, t) for lines with a valid time
    for number, line in enumerate(lines, start=1):
        if not line.text.strip():
            notes.append(f"line {number}: empty")
        if line.event_t is None:
            if number > 1:
                notes.append(f"line {number}: only the first line may have no event_t")
            continue
        t = line.event_t
        if round(t, 2) not in offered_set:
            listed = ", ".join(_fmt(o) for o in sorted(offered))
            notes.append(f"line {number}: {_fmt(t)} s is not an offered time; offered: {listed}")
            continue
        if timed and t <= timed[-1][1] + _EPS:
            prev_number, prev_t = timed[-1]
            notes.append(f"line {number}: {_fmt(t)} s is not after line {prev_number}'s {_fmt(prev_t)} s")
            continue
        timed.append((number, t))
    times = dict(timed)
    if lines and lines[0].event_t is None and timed and timed[0][1] <= start + _EPS:
        notes.append(
            f"line 1: an intro needs picture before line {timed[0][0]}'s moment, and there is none; "
            f"drop the intro or merge it into line {timed[0][0]}"
        )
    for number, line in enumerate(lines, start=1):
        if number > 1 and line.event_t is None:
            continue
        if line.event_t is not None and number not in times:
            continue
        begin = start if line.event_t is None else line.event_t
        later = [t for n, t in timed if n > number and t > begin]
        stop = later[0] if later else end
        budget = word_budget(kept_seconds(entries, begin, stop), wps)
        words = len(line.text.split())
        if words > budget + 1:
            notes.append(f"line {number}: {words} words, budget {budget}")
    return notes


# ---------- placement ----------


def place_block(
    lines: Sequence[Line],
    clips: Sequence[float],
    clip_ids: Sequence[str],
    entries: Sequence[EDLEntry],
    contexts: Sequence[SegContext],
    fps: float,
    *,
    all_entries: Sequence[EDLEntry],
    bounds: Mapping[str, Span],
    drops: Sequence[Drop],
) -> BlockPlacement:
    """Units for one block's contiguous kept entries: one per line, each over its own stretch.

    ``clips`` are the measured seconds of each line's clip and ``clip_ids`` the keys its audio is
    found under. A block whose lines use no moment (one intro line) is placed exactly as
    ``narrated_units`` places it today, with no lead-in. ``all_entries``, ``bounds`` and ``drops``
    are only for that case. Raises ``ValueError`` for lines ``validate_lines`` would reject.
    """
    if not (len(lines) == len(clips) == len(clip_ids)) or not lines:
        raise ValueError("one clip and one clip id per line")
    kept = sorted((e for e in entries if e.action != "cut"), key=lambda e: e.src[0])
    if not kept:
        raise ValueError("a block needs kept picture")
    if all(line.event_t is None for line in lines):
        if len(lines) != 1:
            raise ValueError("only one line may have no event_t")
        return _as_today(clips, clip_ids, kept, contexts, fps, all_entries, bounds, drops)
    if any(line.event_t is None for line in lines[1:]):
        raise ValueError("only the first line may have no event_t")
    by_ctx = {ctx.seg_id: ctx for ctx in contexts}
    pieces = [(e, snapped) for e in kept if (snapped := _snap((e.src[0], e.src[1]), fps)) is not None]
    if not pieces:
        raise ValueError("a block needs kept picture")
    block_start = pieces[0][1][0]
    cuts = [_snap_t(line.event_t, fps) for line in lines if line.event_t is not None]
    if any(b <= a + _EPS for a, b in zip(cuts, cuts[1:], strict=False)):
        raise ValueError("moments must increase")
    if not all(_inside(t, [span for _, span in pieces]) for t in cuts):
        raise ValueError("every moment must be inside the block's kept picture")
    # Stretch owners: a leading silent stretch when there is no intro and picture before moment 1.
    owners: list[int | None] = []
    starts: list[float] = []
    if lines[0].event_t is None:
        if cuts[0] <= block_start + _EPS:
            raise ValueError("an intro needs picture before the first moment")
        owners.append(0)
        starts.append(block_start)
    elif cuts[0] > block_start + _EPS:
        owners.append(None)
        starts.append(block_start)
    first_timed = 1 if lines[0].event_t is None else 0
    for offset, t in enumerate(cuts):
        owners.append(first_timed + offset)
        starts.append(t)
    ends = [*starts[1:], math.inf]
    units: list[Unit] = []
    placed: list[LinePlacement] = []
    clock = 0.0
    for owner, lo, hi in zip(owners, starts, ends, strict=True):
        stretch = [
            (entry, (max(a, lo), min(b, hi))) for entry, (a, b) in pieces if min(b, hi) - max(a, lo) > _EPS
        ]
        need = 0.0 if owner is None else LEAD_S + clips[owner]
        fitted, picture_s, hold = _fit_stretch(stretch, by_ctx, need, fps)
        unit = (
            Unit(pieces=fitted, audio="silence")
            if owner is None
            else Unit(pieces=fitted, audio="clip", block_id=clip_ids[owner])
        )
        if owner is not None:
            placed.append(
                LinePlacement(
                    index=owner,
                    event_out=clock,
                    start=clock + LEAD_S,
                    lead_s=LEAD_S,
                    clip_s=clips[owner],
                    picture_s=picture_s,
                    hold_s=hold,
                )
            )
        units.append(unit)
        clock += unit.seconds
    return BlockPlacement(units=units, lines=placed)


def _fit_stretch(
    stretch: Sequence[tuple[EDLEntry, Span]], by_ctx: Mapping[str, SegContext], need: float, fps: float
) -> tuple[list[Piece], float, float]:
    """The stretch's pieces fitted to ``need`` seconds of audio; also its picture and its hold."""
    pieces = [Piece(src=span) for _, span in stretch]
    ctxs = [by_ctx.get(entry.seg_id) for entry, _ in stretch]
    picture = sum(p.seconds for p in pieces)
    excess = picture - need - MAX_SILENCE_S
    if excess > _EPS:
        pieces = _shorten(pieces, ctxs, excess, fps)
        picture = sum(p.seconds for p in pieces)  # at the new speeds: what plays
    hold = 0.0
    if picture < need - _EPS:
        base = picture  # at speed 1: shortening leaves at least ``need`` seconds, so it never ran
        speed = max(base / need, MIN_SPEED)
        pieces = [replace(p, speed=speed) for p in pieces]
        hold = need - base / speed
        if hold > _EPS:
            last = pieces[-1]
            pieces[-1] = replace(last, freeze_s=last.freeze_s + hold)
        else:
            hold = 0.0
    picture_s = sum(p.src[1] - p.src[0] for p in pieces)
    return pieces, picture_s, hold


def _shorten(
    pieces: list[Piece], ctxs: Sequence[SegContext | None], excess: float, fps: float
) -> list[Piece]:
    """Take ``excess`` seconds out of cuttable, non-idle pieces: speed first, then the last one's tail."""
    can = [i for i, ctx in enumerate(ctxs) if ctx is not None and ctx.cuttable and not context_idle(ctx)]
    if not can:
        return pieces
    out = list(pieces)
    length = sum(out[i].src[1] - out[i].src[0] for i in can)
    cap = min([MAX_SPEED] + [c.max_speed for i in can if (c := ctxs[i]) is not None])
    if cap > 1.0 + _EPS and length > _EPS:
        speed = min(cap, length / max(length - excess, _EPS))
        for i in can:
            out[i] = replace(out[i], speed=speed)
        excess -= length - length / speed
    if excess <= _EPS:
        return out
    last = can[-1]
    ctx = ctxs[last]
    assert ctx is not None
    piece = out[last]
    start, end = piece.src
    keep_to = max(
        (k_end for k_start, k_end in ctx.must_keep if k_start < end and k_end > start), default=start
    )
    floor = max(start + min(ctx.min_dur, end - start), min(keep_to, end))
    new_end = max(floor, end - excess * piece.speed)
    if fps > 0:
        new_end = min(end, math.ceil(new_end * fps - _EPS) / fps)
    out[last] = replace(piece, src=(start, new_end))
    return out


def _as_today(
    clips: Sequence[float],
    clip_ids: Sequence[str],
    kept: Sequence[EDLEntry],
    contexts: Sequence[SegContext],
    fps: float,
    all_entries: Sequence[EDLEntry],
    bounds: Mapping[str, Span],
    drops: Sequence[Drop],
) -> BlockPlacement:
    block_id = kept[0].block_id
    if block_id is None:
        raise ValueError("a narrated block needs a block id")
    today = narrated_units(all_entries, contexts, {block_id: clips[0]}, fps, bounds=bounds, drops=drops)
    mine = [replace(u, block_id=clip_ids[0]) for u in today if u.block_id == block_id]
    hold = sum(p.freeze_s for u in mine for p in u.pieces)
    picture = sum(p.src[1] - p.src[0] for u in mine for p in u.pieces)
    line = LinePlacement(
        index=0, event_out=0.0, start=0.0, lead_s=0.0, clip_s=clips[0], picture_s=picture, hold_s=hold
    )
    return BlockPlacement(units=mine, lines=[line])


def _snap_t(t: float, fps: float) -> float:
    return t if fps <= 0 else round(t * fps) / fps


def _snap(span: Span, fps: float) -> Span | None:
    start, end = _snap_t(span[0], fps), _snap_t(span[1], fps)
    least = 1 / fps if fps > 0 else 0.0
    return (start, end) if end - start >= least - 1e-9 and end > start else None


# ---------- timing check ----------


def line_on_time(placement: BlockPlacement, wps: float, words: Sequence[int] | None = None) -> list[str]:
    """[] when every line starts within ``LATE_S`` after its moment and no stretch holds too long.

    ``words`` (per line, optional) sizes the note from the line's own measured pace, so a short line
    whose clip is mostly the voice's own pauses is not told it has room for more words.
    """
    notes: list[str] = []
    for line in placement.lines:
        late = line.start - line.event_out
        if -_EPS <= late <= LATE_S + _EPS and line.hold_s <= MAX_HOLD_S + _EPS:
            continue
        limit = line.picture_s / MIN_SPEED + MAX_HOLD_S - line.lead_s
        if words is not None and line.clip_s > 0:
            fit = math.floor(words[line.index] * limit / line.clip_s)
        else:
            fit = int(limit * wps)
        notes.append(
            f"line {line.index + 1}: {line.clip_s:.1f} s spoken; "
            f"shorten to ≤ {limit:.1f} s (about {fit} words)"
        )
    return notes
