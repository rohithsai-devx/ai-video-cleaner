"""Chat, message, turn and chat event models.

A ChatEvent is one entry of a chat's append-only log. Saved types are written to chat_events and carry a
`seq`; live types (`phase`, `text_delta`) exist only on the SSE stream and have `seq: null`.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field

from app.contracts.editdoc import MAX_T, ItemKind, Op, SrcSpan
from app.contracts.model import ApiModel


class ChatCreated(ApiModel):
    chat_id: str


class ChatListItem(ApiModel):
    chat_id: str
    title: str
    created_at: datetime


class ItemMention(ApiModel):
    kind: ItemKind
    id: str = Field(min_length=1, max_length=64)


class RangeMention(ApiModel):
    kind: Literal["range"]
    src: SrcSpan


Mention = Annotated[ItemMention | RangeMention, Field(discriminator="kind")]


OutT = Annotated[float, Field(ge=0, le=MAX_T)]
Panel = Literal["script", "media", "voice", "captions", "style"]


def _out_ordered(span: tuple[float, float]) -> tuple[float, float]:
    if span[0] > span[1]:
        raise ValueError("a range needs start <= end")
    return span


class ItemSelection(ApiModel):
    kind: ItemKind
    ids: list[str] = Field(min_length=1, max_length=50)


class RangeSelection(ApiModel):
    range: Annotated[tuple[OutT, OutT], AfterValidator(_out_ordered)]  # output seconds


class ChatView(ApiModel):
    """What the user was looking at when they sent the message, so "cut this" and "here" resolve without
    asking (research §9). The server adds it to the user turn as text, with the playhead mapped to a source
    time and clip. It always describes the draft: chat edits the draft even while a version is open."""

    playhead_out_t: OutT
    selection: ItemSelection | RangeSelection | None = None
    panel: Panel | None = None


class MessageCreate(ApiModel):
    text: str = Field(min_length=1, max_length=4000)
    mentions: list[Mention] = Field(default_factory=list[Mention], max_length=20)
    view: ChatView | None = None
    # true while a turn runs: the message is injected before the agent's next model call
    steer: bool = False


class MessageAccepted(ApiModel):
    turn_id: str  # the new turn, or the running turn a steer joined
    seq: int  # seq of the saved `user` event


class TurnStopAccepted(ApiModel):
    turn_id: str


Phase = Literal["queued", "preparing", "thinking", "running-tool", "complete", "stopped", "error"]


class UserData(ApiModel):
    text: str
    mentions: list[Mention]
    view: ChatView | None = None
    steer: bool


class PhaseData(ApiModel):
    phase: Phase


class ThinkingData(ApiModel):
    summary: str


class TextDeltaData(ApiModel):
    delta: str


class AssistantData(ApiModel):
    text: str


class ToolUseData(ApiModel):
    call_id: str
    tool: str
    label: str  # human-readable, produced by the tool
    input: dict[str, Any]


class ToolResultData(ApiModel):
    call_id: str
    ok: bool
    summary: str
    frames: list[str] | None = None  # image URLs the tool looked at


class DraftChangeData(ApiModel):
    rev_before: int
    rev_after: int
    ops: list[Op]
    changed: list[str]


class UiFocusData(ApiModel):
    """The agent points the user at what it changed: move the playhead and optionally select items. The
    client follows unless the user is scrubbing or playing; the log shows it either way."""

    out_t: float
    selection: ItemSelection | None = None
    label: str = Field(max_length=120)  # e.g. "Clip 3, after the trim"


class SubagentData(ApiModel):
    name: str
    status: Literal["running", "done", "failed"]
    question: str
    answer: str | None = None


class ResultData(ApiModel):
    status: Literal["complete", "stopped", "failed"]
    duration_ms: int
    cost_usd: float
    tokens: int


class ErrorData(ApiModel):
    code: str
    message: str
    retryable: bool


class _EventBase(ApiModel):
    seq: int | None  # null for live-only events
    chat_id: str
    turn_id: str | None = None
    at: datetime


class UserEvent(_EventBase):
    type: Literal["user"]
    data: UserData


class PhaseEvent(_EventBase):
    type: Literal["phase"]
    data: PhaseData


class ThinkingEvent(_EventBase):
    type: Literal["thinking"]
    data: ThinkingData


class TextDeltaEvent(_EventBase):
    type: Literal["text_delta"]
    data: TextDeltaData


class AssistantEvent(_EventBase):
    type: Literal["assistant"]
    data: AssistantData


class ToolUseEvent(_EventBase):
    type: Literal["tool_use"]
    data: ToolUseData


class ToolResultEvent(_EventBase):
    type: Literal["tool_result"]
    data: ToolResultData


class DraftChangeEvent(_EventBase):
    type: Literal["draft_change"]
    data: DraftChangeData


class UiFocusEvent(_EventBase):
    type: Literal["ui_focus"]
    data: UiFocusData


class SubagentEvent(_EventBase):
    type: Literal["subagent"]
    data: SubagentData


class ResultEvent(_EventBase):
    type: Literal["result"]
    data: ResultData


class ErrorEvent(_EventBase):
    type: Literal["error"]
    data: ErrorData


ChatEvent = Annotated[
    UserEvent
    | PhaseEvent
    | ThinkingEvent
    | TextDeltaEvent
    | AssistantEvent
    | ToolUseEvent
    | ToolResultEvent
    | DraftChangeEvent
    | UiFocusEvent
    | SubagentEvent
    | ResultEvent
    | ErrorEvent,
    Field(discriminator="type"),
]
