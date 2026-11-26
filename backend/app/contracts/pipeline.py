"""Models for the worker, the agent graph and the persisted proposal.

Mirrors "Schema: Pydantic models" in docs/design/hld-lld.md. Runtime-only Ctx and Providers
are not here: they hold live clients, so they never cross a boundary.
"""

from collections.abc import Callable
from operator import add
from typing import Annotated, Any, Literal

from pydantic import BaseModel, model_validator
from pydantic.json_schema import SkipJsonSchema

from app.contracts.enums import ProposalSource, RunMode, VoiceMode

Span = tuple[float, float]  # (start_s, end_s) on the source timeline
IssueSource = Literal["check", "reviewer", "user"]


def timeline_duration(span: Span, speed: float, freeze_s: float = 0.0) -> float:
    """Kept screen duration after speed, plus any held frame the renderer adds."""
    if speed <= 0:
        return 0.0
    return (span[1] - span[0]) / speed + freeze_s


class FixOptions(BaseModel):
    pauses: bool = True
    filler: bool = True
    retakes: bool = True
    slow_parts: bool = True


# ---------- preprocessing output ----------


class Word(BaseModel):
    w: str
    start: float
    end: float


class Keyframe(BaseModel):
    frame_id: str
    t: float
    uri: str
    diff: float
    # Change from the previous sampled frame (64 px grayscale mean absolute difference, 0..1). None on
    # rows stored before preprocess measured it: such runs name no moments.
    change: float | None = None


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
    words: list[Word]
    keyframes: list[Keyframe]
    segments: list[Segment]


# ---------- subagent outputs ----------


class Event(BaseModel):
    """A moment a narration line can start on: code found when, the vision model named what."""

    t: float  # source seconds, one of the candidate times code offered
    what: str  # a few words a narrator can say ("opens the Export dialog")


class SegContext(BaseModel):  # vlm_context, one per segment
    seg_id: str
    label: str  # free text, e.g. "waiting for report export"
    reasoning: str  # shown in review UI
    cuttable: bool
    min_dur: float
    max_dur: float
    max_speed: float
    must_keep: list[Span] = []
    screen_text: list[
        str
    ] = []  # meaningful visible terms (no browser/OS/recorder chrome), feeds 'nothing invented'
    actions: list[str] = []  # what the person does, in order ("hovers PRODUCTS", "clicks Blog")
    headings: list[str] = []  # titles, menus, product and section names: the narratable nouns
    by: Literal["code", "vlm"]  # 'code' = the segment's frames did not change, analyst skipped
    # The analyst's verdict: nothing the viewer needs happens here (waiting, loading, idle cursor).
    # None on rows stored before the verdict existed; packet.is_idle reads None as by == "code".
    idle: bool | None = None
    # Named moments in this segment (anchored AI narration). Code sets them; the analyst's describe
    # output never does, so the field is left out of the JSON schema (the describe call's schema
    # stays as it was). Empty on old rows and when anchored narration is off.
    events: SkipJsonSchema[list[Event]] = []


class VideoSummary(BaseModel):
    """What the video shows as a whole, written once after every segment was described."""

    summary: str


class Drop(BaseModel):
    span: Span
    kind: Literal["filler", "false_start", "retake"]
    reason: str


class Step(BaseModel):
    step_id: str
    summary: str
    span: Span
    title: str = ""


class Chapter(BaseModel):
    title: str
    start: float
    end: float


class ScriptLine(BaseModel):
    block_id: str
    text: str
    start: float
    end: float
    overflow_s: float


ChangeKind = Literal["pause", "filler", "retake", "cut", "speed"]
# Who made a saved version: the agent (v1), Fix with AI, a hand edit (spot choices included), Undo, or
# approve filling open spots with defaults. Null on rows saved before the column existed.
ProposalOrigin = Literal["agent", "fix", "edit", "restore", "approve"]


class Change(BaseModel):
    change_id: str
    kind: ChangeKind
    span: Span
    speed: float | None = None
    reason: str
    undone: bool
    origin: ProposalOrigin | None = None  # who first made this change; None from old consumers


class TranscriptContext(BaseModel):  # transcript_context
    steps: list[Step]
    key_terms: list[str]
    drops: list[Drop]


class Line(BaseModel):
    """One spoken line of an AI-voice block, starting on its moment (None: an intro at the block start)."""

    text: str
    event_t: float | None = None


def joined(lines: list[Line]) -> str:
    """A block's text when it has lines: the lines joined with a space."""
    return " ".join(line.text for line in lines)


class ScriptBlock(BaseModel):
    block_id: str
    text: str
    seg_ids: list[str]
    source_span: Span  # where the words came from
    target_min: float  # from the segments' min/max_dur
    target_max: float
    est_dur: float  # words / voice wps
    # Anchored AI narration: one clip per line, each placed on its moment. Empty means one clip for
    # the block, as before (old proposals, the original voice, a block with no narratable moment).
    lines: list[Line] = []

    @model_validator(mode="after")
    def _text_is_lines(self) -> "ScriptBlock":
        if self.lines and joined(self.lines) != self.text:
            raise ValueError("a block with lines has the lines joined with a space as its text")
        return self


class Script(BaseModel):
    style: Literal["clean"] = "clean"
    blocks: list[ScriptBlock]


class EDLEntry(BaseModel):
    seg_id: str
    src: Span
    action: Literal["keep", "cut", "speed"]
    speed: float = 1.0
    # Held-frame seconds are computed at render time, never authored: _fit pads the picture when
    # AI narration overflows it, so the audio is never silently truncated.
    freeze_s: float = 0.0
    block_id: str | None = None
    reasoning: str


class EDLEntryPatch(BaseModel):
    seg_id: str
    action: Literal["keep", "cut", "speed"]
    speed: float = 1.0


class BlockPatch(BaseModel):
    block_id: str
    text: str


class FixPatch(BaseModel):
    """One target, or none: an empty patch is "Keep as is" and changes nothing."""

    entry: EDLEntryPatch | None = None
    block: BlockPatch | None = None

    @model_validator(mode="after")
    def _one_target(self) -> "FixPatch":
        if self.entry is not None and self.block is not None:
            raise ValueError("a fix patch must contain at most one target")
        return self

    @property
    def keeps(self) -> bool:
        """True for "Keep as is": no entry and no block, so choosing it changes nothing."""
        return self.entry is None and self.block is None


KEEP_AS_IS = "Keep as is"


class Fix(BaseModel):
    fix_id: str
    label: str
    patch: FixPatch
    # "code" marks the "Keep as is" choice code added because the agent left it out; approve never
    # picks it as a default (the agent did not choose it).
    by: Literal["agent", "code"] = "agent"


class Spot(BaseModel):
    spot_id: str
    span: Span
    question: str
    fixes: list[Fix]
    chosen_fix_id: str | None = None
    chosen_by: Literal["user", "default"] | None = None
    default_fix_id: str | None = None  # view only: the fix approve would choose for an open spot


class EditPlan(BaseModel):  # video_editor
    entries: list[EDLEntry]


# ---------- orchestrator ----------

Agent = Literal["transcript_context", "script_writer", "video_editor", "spot_writer"]


class IssueItem(BaseModel):
    """One place a grouped issue applies to: a block, its span, and what it is about there."""

    where: str  # block id (never shown to the user)
    span: Span
    detail: str  # plain words, e.g. the terms this part drops


class Issue(BaseModel):
    issue_id: str = ""  # stable id for Fix with AI requests (code assigns it; never shown)
    where: str  # item id: "block_1", "seg_02" (never shown to the user)
    span: Span  # source time range; the UI shows this, e.g. 0:10–0:24
    problem: str  # plain words: "5 s of narration for 7–9.8 s of picture"
    evidence: str = ""  # from the scene packet: what is said / done / on screen there
    fix: str = ""  # "add ~6 words about the hero headline and the offices"
    source: IssueSource
    check: str | None = None  # check name when source == "check"
    structural: bool = False  # needs regrouping / adding items: full redraft, not a patch
    blocking: bool | None = None  # False for a soft finding (never blocks approve); None on old rows
    items: list[IssueItem] = []  # a grouped issue (one card for the run): each place it applies to


class Attempt(BaseModel):
    n: int
    draft: dict[str, Any]  # full merged draft as JSON (Script / EditPlan / …)
    issues: list[Issue]
    score: float  # share of checks passed; reviewer p_yes breaks ties
    p_yes: float | None = None  # reviewer's p_yes for this attempt; None on old rows


class CheckResult(BaseModel):
    name: str
    passed: bool
    target: Agent
    message: str = ""
    ref_id: str | None = None  # block_id / seg_id for UI highlight
    issues: list[Issue] = []  # the plain issues behind ``message``


def merge_by(key: str) -> Callable[[list[Any], list[Any]], list[Any]]:
    """Reducer: insert or replace by id, keeping the first-seen position."""

    def _merge(left: list[Any], right: list[Any]) -> list[Any]:
        out: dict[Any, Any] = {getattr(x, key): x for x in left}
        out.update({getattr(x, key): x for x in right})
        return list(out.values())

    return _merge


class AgentState(BaseModel):  # LangGraph state (thread_id = run_id)
    run_id: str
    mode: RunMode
    voice: VoiceMode
    voice_wps: float  # measured words/sec of chosen voice
    intent: str = ""  # the maker's "what this video is for"; empty when they gave none
    summary: str = ""  # what the video shows as a whole; the writer uses it, no check reads it
    pre: PreprocessResult
    fix_options: FixOptions = FixOptions()
    seg_contexts: Annotated[list[SegContext], merge_by("seg_id")] = []
    transcript_ctx: TranscriptContext | None = None
    script: Script | None = None
    edit_plan: EditPlan | None = None
    spots: list[Spot] = []
    stage: Literal["context", "script", "edit", "done"] = "context"
    attempts_log: dict[str, list[Attempt]] = {}  # per node: every draft and its open issues
    checks: list[CheckResult] = []
    flags: Annotated[list[str], add] = []
    source: ProposalSource = "agent"  # a viewer's draft, including Fix with AI, is "user"
    clip_seconds: dict[str, float] = {}  # measured AI-voice length by block_id; empty until spoken
    # Fix with AI on chosen cards: the block ids the writer may change. None is the whole script (a
    # free-text request, or a first draft). A block a hard check fails on after the fix is added.
    fix_scope: list[str] | None = None


# ---------- persisted proposal (proposals row) ----------


class Proposal(BaseModel):
    run_id: str
    version: int
    source: ProposalSource
    origin: ProposalOrigin | None = None
    script: Script
    edit_plan: EditPlan
    seg_contexts: list[SegContext]
    transcript_ctx: TranscriptContext
    checks: list[CheckResult]
    flags: list[str]
    spots: list[Spot] = []
    issues: list[Issue] = []  # open issues shown as review cards (check issues block approval)


__all__ = [
    "Attempt",
    "Issue",
    "IssueItem",
    "IssueSource",
    "KEEP_AS_IS",
    "Agent",
    "AgentState",
    "Change",
    "ChangeKind",
    "ProposalOrigin",
    "Chapter",
    "CheckResult",
    "Drop",
    "BlockPatch",
    "EDLEntry",
    "EDLEntryPatch",
    "EditPlan",
    "Event",
    "Fix",
    "FixPatch",
    "FixOptions",
    "Keyframe",
    "Line",
    "PreprocessResult",
    "Proposal",
    "Script",
    "ScriptBlock",
    "ScriptLine",
    "SegContext",
    "Segment",
    "Spot",
    "Span",
    "Step",
    "TranscriptContext",
    "VideoSummary",
    "Word",
    "joined",
    "merge_by",
    "timeline_duration",
]
