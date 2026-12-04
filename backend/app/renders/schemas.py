"""Render request and response models. Progress and failure live on the render's Job (contracts/jobs.py)."""

from typing import Literal
from uuid import UUID

from app.contracts.jobs import Job
from app.contracts.model import ApiModel

RenderPreset = Literal["mp4_1080", "mp4_720", "gif", "srt"]


class RenderCreate(ApiModel):
    version_id: UUID
    preset: RenderPreset


class RenderQueued(ApiModel):
    """The new render, or the existing one when this version and preset were already rendered or are
    rendering (renders are single-flight per version and preset, so a repeat create is idempotent)."""

    render_id: str
    job: Job


class Render(ApiModel):
    id: str
    version_id: str
    preset: RenderPreset
    url: str | None = None  # signed download URL once the job is done
    job: Job
