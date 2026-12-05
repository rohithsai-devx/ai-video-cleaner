"""Models for the preprocessing output (the disassembler). See docs/design/stepwise-editor.md §8."""

from pydantic import BaseModel, Field

Span = tuple[float, float]  # (start_s, end_s) on the source timeline


class Word(BaseModel):
    w: str
    start: float
    end: float


class Keyframe(BaseModel):
    frame_id: str
    t: float
    uri: str
    diff: float
    # Change from the previous sampled frame (64 px grayscale mean absolute difference, 0..1).
    change: float | None = None
    # Center of a small, localized pixel change for the vision model to confirm.
    cursor_hint: tuple[float, float] | None = None


class Segment(BaseModel):
    seg_id: str
    start: float
    end: float
    frame_ids: list[str]
    active: bool


class PreprocessResult(BaseModel):
    mezz_uri: str
    audio_uri: str
    peaks_uri: str | None = None
    duration: float
    fps: float
    width: int
    height: int
    loudness_lufs: float | None = None
    removed_spans: list[Span] = Field(default_factory=list)
    words: list[Word]
    keyframes: list[Keyframe]
    segments: list[Segment]
