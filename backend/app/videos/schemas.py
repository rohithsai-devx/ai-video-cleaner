"""Video request and response models."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.contracts.enums import VideoStatus
from app.contracts.jobs import Job
from app.contracts.model import ApiModel
from app.contracts.preferences import Preferences

CaptureSurface = Literal["browser", "window", "monitor"]  # getDisplayMedia's displaySurface
# A run on the video whose latest attempt failed: preparing the upload, the first draft, an export, narration.
FailedRun = Literal["preprocess", "draft", "render", "voice"]


class Page[T](ApiModel):
    items: list[T]
    next_cursor: str | None = None


class VideoCreate(ApiModel):
    title: str = Field(default="Untitled recording", min_length=1, max_length=200)
    intent: str | None = Field(default=None, max_length=2000)  # what this video is for
    settings: Preferences = Field(default_factory=Preferences)  # snapshot of the pre-record choices
    capture_surface: CaptureSurface | None = None


class VideoUpdate(ApiModel):
    title: str = Field(min_length=1, max_length=200)


class VideoCreated(ApiModel):
    video_id: str
    upload_url: str
    poster_upload_url: str | None = None  # null if the poster session could not be opened


class VideoUploaded(ApiModel):
    """Optional metadata the recorder knows at upload time; all fields may be omitted."""

    duration_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)
    fps: float | None = Field(default=None, gt=0, allow_inf_nan=False)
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


class Video(ApiModel):
    id: str
    workspace_id: str
    title: str
    status: VideoStatus
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    created_at: datetime
    updated_at: datetime
    playback_url: str | None = None
    poster_url: str | None = None
    original_download_url: str | None = None
    intent: str | None = None
    settings: Preferences | None = None  # null for recordings made before preferences existed
    capture_surface: CaptureSurface | None = None
    error: str | None = None  # why processing failed, when status is failed
    head_version_n: int | None = None  # the newest saved version's number; null before v1
    failed_runs: list[FailedRun] = Field(default_factory=list)  # what POST /videos/{id}/retry re-queues


class InputEventIn(ApiModel):
    t: float = Field(ge=0, allow_inf_nan=False)  # recording seconds
    kind: Literal["click", "scroll", "key"]
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    button: Literal["left", "right", "middle"] | None = None


class InputEventsCreate(ApiModel):
    """Exact input events from a capture source; v1 writes vision events server-side instead."""

    source: Literal["extension", "desktop"]
    events: list[InputEventIn] = Field(min_length=1, max_length=5000)


# --- video-level stream (GET /videos/{id}/events): non-chat updates ---


class VideoStatusData(ApiModel):
    status: VideoStatus
    stage: str | None = None  # a readable step while processing, e.g. "Transcribing"


class VideoStatusEvent(ApiModel):
    type: Literal["video.status"]
    data: VideoStatusData


class DraftChangedData(ApiModel):
    rev: int
    by: Literal["agent", "user"]


class DraftChangedEvent(ApiModel):
    type: Literal["draft.changed"]
    data: DraftChangedData


class AudioReadyData(ApiModel):
    line_id: str
    dur: float
    url: str


class AudioReadyEvent(ApiModel):
    type: Literal["audio.ready"]
    data: AudioReadyData


class JobUpdatedEvent(ApiModel):
    """A render, voice or preprocess job changed status or progress (design §10 Jobs)."""

    type: Literal["job.updated"]
    data: Job


VideoEvent = Annotated[
    VideoStatusEvent | DraftChangedEvent | AudioReadyEvent | JobUpdatedEvent,
    Field(discriminator="type"),
]
