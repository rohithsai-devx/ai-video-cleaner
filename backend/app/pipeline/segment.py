"""Scene segments that follow activity.

Boundaries, strongest first:

1. scene cuts: a sampled frame whose ffmpeg scene score (``Keyframe.diff``) exceeds ``epsilon``;
   short pieces are merged as before.
2. activity boundaries, placed in this order: the edges of a speech pause of at least PAUSE_S
   (longest pause first), a screen event (one frame whose 64 px grayscale change, ``Keyframe.change``,
   reaches EVENT; largest first), and the edges of a still stretch (consecutive frames whose change
   stays below STILL for at least STILL_S; longest first). A screen recording rarely reaches the
   scene threshold, so without these every segment was the 15 s fallback; with them a wait or a
   watched playback tends to get its own segment.
3. the ``max_s`` split, the fallback for a long stretch with no boundary.

These are mechanical limits on where a boundary may go; what a segment is (work, waiting, idle) is
the screen analyst's call. An activity boundary is placed only where both sides stay at least
MIN_PART_S long, and only while the total stays within ``segment_cap``. Frames without ``change``
(rows stored before it was measured) give no still or event boundaries.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from app.contracts.pipeline import Keyframe, Segment, Word

# Grayscale change per sampled frame (0..1). A still screen measures about 1e-4; a moving cursor or a
# playing preview about 1e-3 to 3e-3; a click that opens a panel or dialog 1e-2 and more.
STILL = 1e-3
EVENT = 1e-2
STILL_S = 5.0  # a still stretch this long is a candidate wait
PAUSE_S = 3.0  # a gap between words this long is a candidate pause
MIN_PART_S = 3.0  # an activity boundary never leaves a piece shorter than this
CAP_EVERY_S = 5.0  # at most one segment per this many seconds ...
CAP_FACTOR = 2  # ... and at most this many times the scene-and-split count
# Placement order. A pause is where the speaker ends a step, so it goes first; a still stretch is
# the weakest signal (a person reading or thinking is also still).
_PAUSE, _EVENT, _STILL = 3, 2, 1


@dataclass(frozen=True)
class _Candidate:
    t: float
    rank: tuple[int, float]  # (tier, strength): higher is placed first


def segment(
    frames: Sequence[Keyframe],
    *,
    end_s: float,
    epsilon: float = 0.3,
    min_s: float = 2,
    max_s: float = 15,
    words: Sequence[Word] = (),
) -> list[Segment]:
    end = float(end_s)
    cuts = {0.0, end}
    for frame in frames:
        if frame.diff > epsilon and 0.0 < frame.t < end:
            cuts.add(float(frame.t))
    points = sorted(cuts)
    bounds = [(points[i], points[i + 1]) for i in range(len(points) - 1)]
    bounds = _merge_short(bounds, min_s)
    cap = segment_cap(len(_split_long(bounds, min_s, max_s)), end)
    for candidate in sorted(_candidates(frames, words, end), key=lambda c: c.rank, reverse=True):
        placed = _place(bounds, candidate.t)
        if placed is not None and len(_split_long(placed, min_s, max_s)) <= cap:
            bounds = placed
    bounds = _split_long(bounds, min_s, max_s)
    return [_make(frames, i, start, stop, epsilon) for i, (start, stop) in enumerate(bounds)]


def segment_cap(baseline: int, end_s: float) -> int:
    """The most segments a recording may get: one per CAP_EVERY_S seconds and no more than
    CAP_FACTOR times the scene-and-split count, never fewer than that count."""
    return max(baseline, min(CAP_FACTOR * baseline, int(end_s // CAP_EVERY_S)))


def _candidates(frames: Sequence[Keyframe], words: Sequence[Word], end_s: float) -> list[_Candidate]:
    out: list[_Candidate] = []
    ordered = sorted(frames, key=lambda f: f.t)
    # Still stretches: the stretch owns its still-looking frames, from the frame after the last
    # movement up to (not including) the first frame that moves again.
    run_start: int | None = None
    for k, frame in enumerate([*ordered, None]):
        still = frame is not None and frame.change is not None and frame.change < STILL
        if still and run_start is None:
            run_start = k
        if not still and run_start is not None:
            first = ordered[max(run_start - 1, 0)].t
            last = frame.t if frame is not None else end_s
            if last - first >= STILL_S:
                out += [_Candidate(first, (_STILL, last - first)), _Candidate(last, (_STILL, last - first))]
            run_start = None
    for frame in ordered:
        if frame.change is not None and frame.change >= EVENT:
            out.append(_Candidate(frame.t, (_EVENT, frame.change)))
    spoken = sorted(words, key=lambda w: w.start)
    for before, after in zip(spoken, spoken[1:], strict=False):
        gap = after.start - before.end
        if gap >= PAUSE_S:
            out += [_Candidate(before.end, (_PAUSE, gap)), _Candidate(after.start, (_PAUSE, gap))]
    return [c for c in out if 0.0 < c.t < end_s]


def _place(bounds: list[tuple[float, float]], t: float) -> list[tuple[float, float]] | None:
    """``bounds`` with a cut at ``t``, or None when it would leave a piece under MIN_PART_S."""
    for i, (start, stop) in enumerate(bounds):
        if start < t < stop:
            if t - start < MIN_PART_S or stop - t < MIN_PART_S:
                return None
            return [*bounds[:i], (start, t), (t, stop), *bounds[i + 1 :]]
    return None


def _merge_short(bounds: list[tuple[float, float]], min_s: float) -> list[tuple[float, float]]:
    parts = list(bounds)
    i = 0
    while i < len(parts):
        start, end = parts[i]
        if end - start >= min_s or len(parts) == 1:
            i += 1
            continue
        if i == 0:
            parts[1] = (start, parts[1][1])
            del parts[0]
            continue
        parts[i - 1] = (parts[i - 1][0], end)
        del parts[i]
    return parts


def _split_long(bounds: list[tuple[float, float]], min_s: float, max_s: float) -> list[tuple[float, float]]:
    if max_s <= 0:
        return list(bounds)
    out: list[tuple[float, float]] = []
    for start, end in bounds:
        cursor = start
        while end - cursor > max_s:
            cut_at = cursor + max_s
            tail = (end - cursor) - max_s
            if tail < min_s and end - min_s - cursor >= min_s:
                cut_at = end - min_s
            if cut_at <= cursor:
                break
            out.append((cursor, cut_at))
            cursor = cut_at
        if cursor < end:
            out.append((cursor, end))
    return out


def _make(frames: Sequence[Keyframe], index: int, start: float, end: float, epsilon: float) -> Segment:
    # Half-open: a frame on the boundary belongs to the segment that starts there.
    owned = [frame for frame in frames if start <= frame.t < end]
    return Segment(
        seg_id=f"seg_{index + 1:02d}",
        start=start,
        end=end,
        frame_ids=[frame.frame_id for frame in owned],
        active=max((frame.diff for frame in owned), default=0.0) > epsilon,
    )
