"""Video request and response models."""

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.contracts.enums import VideoStatus
from app.runs.schemas import RunSummary


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


class VideoCreate(BaseModel):
    title: str = Field(default="Untitled recording", min_length=1, max_length=200)


class VideoCreated(BaseModel):
    video_id: str
    upload_url: str
    poster_upload_url: str | None = None  # null if the poster session could not be opened


class VideoUploaded(BaseModel):
    """Optional metadata the recorder knows at upload time; all fields may be omitted."""

    duration_s: float | None = Field(default=None, gt=0)
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)
    fps: float | None = Field(default=None, gt=0)
    # [start, end] in recording seconds where the Stepwise tab itself was on screen.
    self_spans: list[tuple[float, float]] | None = None

    @model_validator(mode="after")
    def _spans_fit_the_recording(self) -> "VideoUploaded":
        spans = self.self_spans
        if not spans:
            return self
        if len(spans) > 50:
            raise ValueError("at most 50 self_spans")
        last_end = -1.0
        for start, end in spans:
            if start < 0 or start >= end:
                raise ValueError("each self_span needs 0 <= start < end")
            if start < last_end:
                raise ValueError("self_spans must be sorted and non-overlapping")
            if self.duration_s is not None and end > self.duration_s + 0.5:
                raise ValueError("a self_span ends after the recording")
            last_end = end
        return self


class Video(BaseModel):
    id: str
    workspace_id: str
    title: str
    status: VideoStatus
    duration_s: float | None = None
    estimated_run_seconds: int | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    created_at: datetime
    updated_at: datetime
    current_run: RunSummary | None = None
    output_run_id: str | None = None  # the run whose render is the output; null before one is done
    playback_url: str | None = None
    poster_url: str | None = None
    original_url: str | None = None
    download_url: str | None = None
    original_download_url: str | None = None
