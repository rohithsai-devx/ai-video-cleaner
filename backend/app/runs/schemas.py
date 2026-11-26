"""Run request, response and proposal-review models."""

from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.contracts.enums import RunMode, RunStatus, VoiceMode
from app.contracts.events import RunFailedEvent
from app.contracts.pipeline import (
    Change,
    Chapter,
    EditPlan,
    FixOptions,
    Issue,
    Proposal,
    Script,
    ScriptLine,
    SegContext,
    Span,
    Spot,
)


def _stale_lines_dropped(script: Any) -> Any:
    """A hand-edited block arrives with its old lines; the server re-splits them from the saved
    version (``anchoring.with_lines_of``), so lines that no longer spell the text are dropped here
    instead of failing validation."""
    if not isinstance(script, dict) or not isinstance(script.get("blocks"), list):
        return script
    blocks: list[Any] = []
    for raw in script["blocks"]:
        if isinstance(raw, dict) and raw.get("lines") and isinstance(raw.get("text"), str):
            texts = [line.get("text") if isinstance(line, dict) else None for line in raw["lines"]]
            strings = [text for text in texts if isinstance(text, str)]
            if len(strings) != len(texts) or " ".join(strings) != raw["text"]:
                raw = {**raw, "lines": []}
        blocks.append(raw)
    return {**script, "blocks": blocks}


class RunSummary(BaseModel):
    run_id: str
    status: RunStatus
    stage: str | None = None


class NeedsYouSummary(BaseModel):
    """Review cards by what they ask of the viewer (needs_you.needs_you_summary)."""

    blocking: int = 0  # failed checks that block approve
    questions: int = 0  # spots with no chosen fix
    suggestions: int = 0  # soft checks and reviewer notes; never gate anything


class LastFix(BaseModel):
    """The outcome of the run's latest Fix with AI (runs.last_fix)."""

    status: Literal["landed", "failed", "dropped"]
    base_version: int
    version: int | None = None  # the version it saved, when it landed
    message: str = ""
    at: datetime | None = None
    # Blocks the fix reworded beyond the cards it was asked about, because a check failed there.
    widened: list[str] = []


class RunListItem(BaseModel):
    run_id: str
    status: RunStatus
    created_at: datetime
    voice: VoiceMode
    voice_id: str | None
    needs_you: int = 0  # blocking cards plus unanswered questions
    needs_you_summary: NeedsYouSummary = Field(default_factory=NeedsYouSummary)


class VoiceOption(BaseModel):
    id: str
    label: str
    hint: str
    sample_path: str


class VoiceList(BaseModel):
    default_voice_id: str
    voices: list[VoiceOption]


class RunCreate(BaseModel):
    mode: RunMode
    voice: VoiceMode
    voice_id: str | None = Field(default=None, min_length=1)
    intent: str | None = Field(
        default=None, max_length=1000, description="What this video is for, in the maker's words."
    )
    fix_options: FixOptions = Field(default_factory=FixOptions)

    @model_validator(mode="after")
    def _voice_id_iff_ai(self) -> Self:
        if (self.voice == "ai") != (self.voice_id is not None):
            raise ValueError("voice_id is required when voice is 'ai' and must be omitted otherwise")
        return self


class RunCreated(BaseModel):
    run_id: str


class Run(BaseModel):
    id: str
    video_id: str
    mode: RunMode
    voice: VoiceMode
    voice_id: str | None = None
    intent: str | None = None  # what this video is for, in the maker's words; null when not given
    summary: str | None = None  # what the video shows as a whole; null until the agent stage writes it
    fix_options: FixOptions = Field(default_factory=FixOptions)
    status: RunStatus
    stage: str | None = None
    attempt: int = Field(ge=1)
    flags: list[str] = []
    error: RunFailedEvent | None = None
    last_fix: LastFix | None = None
    # While fixing: "waiting" until the worker picks the fix up, then "running". Null otherwise.
    fix_phase: Literal["waiting", "running"] | None = None
    output_run_id: str | None = None  # the run whose render the video shows; null before any is done
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ProposalUpdate(BaseModel):
    base_version: int = Field(description="The version this edit was made on; 409 version_conflict if stale.")
    script: Script
    edit_plan: EditPlan
    seg_contexts: list[SegContext]
    chosen_fixes: dict[str, str] = Field(default_factory=dict)

    @field_validator("script", mode="before")
    @classmethod
    def _script(cls, value: Any) -> Any:
        return _stale_lines_dropped(value)


class ApproveRequest(BaseModel):
    base_version: int | None = Field(
        default=None, description="Version being approved; 409 version_conflict if stale; omit for latest."
    )


class KeyframeThumb(BaseModel):
    frame_id: str
    t: float
    url: str  # signed URL, never a gs:// URI


class PreviewPiece(BaseModel):
    """One source span of the picture at ``speed``, then its last frame held for ``freeze_s``."""

    src: Span
    speed: float = 1.0
    freeze_s: float = 0.0


class PreviewUnit(BaseModel):
    """One render unit (timeline.Unit): picture pieces and the one sound over them, in output order."""

    pieces: list[PreviewPiece]
    audio: Literal["source", "clip", "silence"]
    block_id: str | None = None
    seconds: float  # output duration of the unit
    clip_key: str | None = Field(
        default=None,
        description="Key of the clip this unit plays in Preview.clips: the block_id, or block_id#k for "
        "line k of an anchored block. Null when nothing is spoken from a clip.",
    )
    audio_offset: float = Field(
        default=0.0, description="Seconds of silence at the start of the unit before its clip plays."
    )


class PreviewClip(BaseModel):
    url: str  # signed URL of the narration clip
    duration_s: float  # measured duration


class Preview(BaseModel):
    """What review plays: render's own plan for this version."""

    voice: VoiceMode
    units: list[PreviewUnit]
    clips: dict[str, PreviewClip | None] = Field(
        default_factory=dict,
        description="Per clip key (a unit's clip_key: block_id, or block_id#k for an anchored line); "
        "null while the clip is still generating.",
    )
    failed_blocks: list[str] = Field(
        default_factory=list, description="Blocks whose voice task gave up; the UI offers Retry."
    )
    failure_counts: dict[str, int] = Field(
        default_factory=dict, description="Failure count per block; increases when a retry fails."
    )
    original_audio_url: str | None = Field(
        default=None, description="Signed URL of the recording's own audio (16 kHz mono)."
    )


class PreviewRequest(BaseModel):
    """POST /runs/{id}/preview: plan an unsaved draft (dry-run plan_render, no save, no TTS)."""

    script: Script
    edit_plan: EditPlan
    seg_contexts: list[SegContext]

    @field_validator("script", mode="before")
    @classmethod
    def _script(cls, value: Any) -> Any:
        return _stale_lines_dropped(value)


class PreviewDraft(BaseModel):
    """POST /runs/{id}/preview reply: the draft's dry-run plan plus its would-be review issues.

    ``issues`` are the cards a save of this draft would store (same checks, same ids), so the
    review screen can show the draft's problems before it is saved. Empty when it passes.
    """

    units: list[PreviewUnit]
    issues: list[Issue] = Field(default_factory=list)


class FixRequest(BaseModel):
    """POST /runs/{id}/fix: Fix with AI on chosen issues and/or a free-text instruction."""

    base_version: int = Field(description="Version the fix starts from; dropped if no longer the latest.")
    issue_ids: list[str] = Field(default_factory=list)
    instruction: str | None = Field(default=None, max_length=1000)
    span: Span | None = Field(
        default=None, description="Moment an instruction is about; whole video if omitted."
    )


class RestoreRequest(BaseModel):
    """POST /runs/{id}/proposal/restore: Undo a fix by saving an earlier version as the new latest."""

    base_version: int = Field(description="The current latest version; 409 version_conflict if stale.")
    version: int = Field(ge=1, description="The earlier version to bring back.")


class VoiceRetryRequest(BaseModel):
    """POST /runs/{id}/voice/retry: re-enqueue the voice task for blocks whose clip failed."""

    block_ids: list[str] = Field(min_length=1)


class ProposalView(BaseModel):
    """GET/PUT /runs/{id}/proposal: the latest proposal plus keyframe thumbnail URLs."""

    proposal: Proposal
    keyframes: list[KeyframeThumb] = []
    changes: list[Change] = []
    spots: list[Spot] = []
    chapters: list[Chapter] = []
    script_lines: list[ScriptLine] = []
    waveform_url: str | None = None
    preview: Preview | None = None
    needs_you_summary: NeedsYouSummary = Field(default_factory=NeedsYouSummary)
