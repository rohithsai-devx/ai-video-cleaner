"""Job models live in app.contracts.jobs (renders, voice and the video stream embed them)."""

from app.contracts.jobs import Job, JobError

__all__ = ["Job", "JobError"]
