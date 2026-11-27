"""S1: segments follow activity (still stretches, screen events, speech pauses), not a 15 s grid."""

from collections.abc import Sequence

from app.contracts.pipeline import Keyframe, Word
from app.pipeline.segment import (
    EVENT,
    MIN_PART_S,
    STILL,
    segment,
    segment_cap,
)

MOVING = 2 * STILL  # a moving cursor or a playing preview
QUIET = STILL / 10  # encoder noise on a still screen


def _frames(changes: Sequence[float | None]) -> list[Keyframe]:
    """One frame per second; ``changes[k]`` is frame k's change from the frame before."""
    return [
        Keyframe(frame_id=f"f{k}", t=float(k), uri=f"gs://b/f{k}.jpg", diff=2e-5, change=change)
        for k, change in enumerate(changes)
    ]


def _bounds(
    frames: list[Keyframe], end_s: float, words: list[Word] | None = None
) -> list[tuple[float, float]]:
    return [(s.start, s.end) for s in segment(frames, end_s=end_s, words=words or [])]


def test_without_change_or_words_the_old_grid_is_kept() -> None:
    """Rows stored before ``change`` existed segment exactly as before."""
    frames = _frames([None] * 45)
    assert _bounds(frames, 45.0) == [(0.0, 15.0), (15.0, 30.0), (30.0, 45.0)]


def test_a_still_stretch_inside_activity_gets_its_own_segment() -> None:
    # moving 0-11, still 12-23 (the screen stops after frame 11), moving again from 24
    changes = [MOVING] * 12 + [QUIET] * 12 + [MOVING] * 21
    bounds = _bounds(_frames(changes), 45.0)
    assert (11.0, 24.0) in bounds
    assert len({round(b - a, 3) for a, b in bounds}) > 1  # lengths vary


def test_a_screen_event_starts_a_segment() -> None:
    changes: list[float | None] = [MOVING] * 30
    changes[17] = EVENT * 5  # a dialog opens
    bounds = _bounds(_frames(changes), 30.0)
    assert any(a == 17.0 for a, _ in bounds)


def test_a_long_speech_pause_bounds_a_segment_even_when_the_screen_moves() -> None:
    words = [Word(w="first", start=1.0, end=9.0), Word(w="later", start=19.0, end=28.0)]
    bounds = _bounds(_frames([MOVING] * 30), 30.0, words)
    assert (9.0, 19.0) in bounds


def test_no_activity_boundary_leaves_a_piece_shorter_than_the_minimum() -> None:
    changes: list[float | None] = [MOVING] * 40
    for k in (3, 5, 7, 9, 20, 21, 22):
        changes[k] = EVENT * 2
    bounds = _bounds(_frames(changes), 40.0)
    assert all(b - a >= MIN_PART_S for a, b in bounds)


def test_the_segment_count_stays_within_the_cap() -> None:
    # an event every 3 s: far more candidates than the cap allows
    changes: list[float | None] = [EVENT * 2 if k % 3 == 0 else MOVING for k in range(120)]
    words = [Word(w=f"w{k}", start=k * 7.0, end=k * 7.0 + 0.5) for k in range(17)]
    bounds = _bounds(_frames(changes), 120.0, words)
    baseline = 8  # 120 s on the 15 s grid
    assert len(bounds) <= segment_cap(baseline, 120.0) == 16
    assert bounds[0][0] == 0.0 and bounds[-1][1] == 120.0
    assert all(a[1] == b[0] for a, b in zip(bounds, bounds[1:], strict=False))


def test_segment_cap_never_drops_below_the_baseline() -> None:
    assert segment_cap(10, 150.0) == 20  # twice the baseline, under one per 5 s (30)
    assert segment_cap(10, 60.0) == 12  # one per 5 s
    assert segment_cap(10, 20.0) == 10  # never fewer than scene cuts and the split give
