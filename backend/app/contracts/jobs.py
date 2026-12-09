"""One job shape for slow work: renders, voice synthesis and preprocessing (design §10 Jobs).

Jobs are durable rows, not in-process tasks: reading a job is idempotent, a client that reconnects reads the
same job again, and cancelling one that cannot stop answers a typed `not_cancellable` instead of claiming
success (research §2: [OBS] jobs died with the process and cancel said "not stoppable" without a code).
"""

from typing import Literal

from pydantic import Field

from app.contracts.model import ApiModel

JobKind = Literal["render", "voice", "preprocess", "agent"]
JobStatus = Literal["queued", "running", "done", "failed", "cancelled"]
JobErrorCode = Literal[
    "source_missing",  # the recording or a narration clip is gone from storage
    "encoder_failed",  # ffmpeg exited non-zero
    "provider_failed",  # a model or speech provider failed after its retries
    "timed_out",
    "cancelled",
    "internal",
]


class JobError(ApiModel):
    code: JobErrorCode
    message: str


class Job(ApiModel):
    id: str
    kind: JobKind
    subject_id: str  # the render id for a render; the video id for voice and preprocess
    status: JobStatus
    pct: int = Field(ge=0, le=100)
    error: JobError | None = None  # set when status is failed
    cancellable: bool  # false once the work cannot be stopped (e.g. the final upload has started)
