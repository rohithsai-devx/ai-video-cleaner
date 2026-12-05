"""The edit document (EditDoc), the ops that change it, issues, and the views the API returns.

See docs/design/stepwise-editor.md §7 (doc), §9 (ops, issues) and §10 (EditDocView, PlaybackPlan, MediaView).
All times are source seconds on the processed recording (the mezzanine) unless a name says `out`. Every model
here is closed (`extra="forbid"`), every choice is a closed enum and every number is bounded: this is the
mechanical, per-field half of §9's validation. Checks that need the whole doc (ids exist, spans inside the
recording) belong to the ops service.
"""

from typing import Annotated, Literal

from pydantic import AfterValidator, ConfigDict, Field, model_validator

from app.contracts.effects import EffectModel
from app.contracts.model import ApiModel

# Recordings are capped at 15 minutes (shared/config.py MAX_RECORDING_SECONDS); this bound only needs to be
# a safe mechanical ceiling for any source or output time.
MAX_T = 7200.0


class Closed(ApiModel):
    """Unknown keys are refused, so a typo never round-trips silently (research §7.1: [OBS] loose apply)."""

    model_config = ConfigDict(extra="forbid")


def _ordered(span: tuple[float, float]) -> tuple[float, float]:
    start, end = span
    if start < 0 or start >= end or end > MAX_T:
        raise ValueError(f"a span needs 0 <= start < end <= {MAX_T:g}")
    return span


# (start_s, end_s) on the source timeline, start < end.
SrcSpan = Annotated[tuple[float, float], AfterValidator(_ordered)]
Seconds = Annotated[float, Field(ge=0, le=MAX_T)]
Text = Annotated[str, Field(max_length=500)]
Unit = Annotated[float, Field(ge=0, le=1)]
Speed = Annotated[float, Field(ge=0.5, le=4)]
FreezeS = Annotated[float, Field(ge=0, le=5)]
ZoomScale = Annotated[float, Field(ge=1, le=4)]
EaseS = Annotated[float, Field(ge=0.1, le=1.0)]
TitleDur = Annotated[float, Field(ge=0.5, le=6)]
TitleText = Annotated[str, Field(min_length=1, max_length=120)]
ClipLabel = Annotated[str, Field(max_length=80)]
GainDb = Annotated[float, Field(ge=-20, le=10)]
BlurStrength = Annotated[float, Field(ge=0.2, le=1)]
ItemId = Annotated[str, Field(min_length=1, max_length=64)]
# A name an add-op gives its new item so later ops in the same batch can refer to it before the server
# assigns the real id; the write result maps each one to the real id (`created`).
TempId = Annotated[str, Field(pattern=r"^tmp_[A-Za-z0-9_]{1,24}$")]
HexColor = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]

VoiceMode = Literal["ai", "original", "none"]
# The voice catalog (shared/voices.json); tests/voice/test_api.py checks the two stay equal.
VoiceId = Literal["coral", "ash", "sage"]
CaptionStyle = Literal["box", "bold", "minimal"]
CaptionPosition = Literal["bottom", "top"]
TitleAt = Literal["start", "end"]
AudioStatus = Literal["pending", "ready", "failed"]
ClickSource = Literal["extension", "desktop", "vision"]
# Kinds of doc items a user can select or mention and the agent can focus.
ItemKind = Literal["clip", "line", "zoom", "title", "blur"]


class Rect(Closed):
    """A box on the source frame, normalized 0..1 (x, y = top-left corner); it must lie inside the frame."""

    x: Unit
    y: Unit
    w: Annotated[float, Field(ge=0.01, le=1)]
    h: Annotated[float, Field(ge=0.01, le=1)]

    @model_validator(mode="after")
    def _inside(self) -> "Rect":
        if self.x + self.w > 1 + 1e-9 or self.y + self.h > 1 + 1e-9:
            raise ValueError("the rect must lie inside the frame (x + w <= 1, y + h <= 1)")
        return self


class CropRect(Rect):
    """The visible part of the source frame. At least a fifth of each side so the output stays legible;
    the output takes this rect's aspect (design §15)."""

    w: Annotated[float, Field(ge=0.2, le=1)]  # pyright: ignore[reportIncompatibleVariableOverride]
    h: Annotated[float, Field(ge=0.2, le=1)]  # pyright: ignore[reportIncompatibleVariableOverride]


class Clip(Closed):
    id: ItemId
    src: SrcSpan
    speed: Speed = 1.0
    freeze_s: FreezeS = 0.0
    label: ClipLabel = ""


class Line(Closed):
    id: ItemId
    clip_id: ItemId
    offset: Seconds  # seconds from the clip's start, in output time
    text: Text


class VoiceSettings(Closed):
    mode: VoiceMode = "ai"
    voice_id: VoiceId = "coral"


class CaptionSettings(Closed):
    enabled: bool = True
    style: CaptionStyle = "box"
    position: CaptionPosition = "bottom"


class AudioSettings(Closed):
    """Levels for the recording's own audio and the AI narration; `normalize` brings the mix to the
    loudness target in the effect model (render does it for real; the plan carries the resulting gains)."""

    source_gain_db: GainDb = 0.0
    narration_gain_db: GainDb = 0.0
    normalize: bool = True


class Zoom(Closed):
    id: ItemId
    src: SrcSpan
    x: Unit  # target point on the source frame
    y: Unit
    scale: ZoomScale
    ease_s: EaseS = 0.4  # ramp in and ramp out, each; the curve itself is code (effects.py)


class Blur(Closed):
    """A redaction box over part of the source frame for a source range (emails, keys, names)."""

    id: ItemId
    src: SrcSpan
    rect: Rect
    strength: BlurStrength = 0.6  # 1 = fully unreadable; the radius in pixels is in the effect model


class CursorSettings(Closed):
    highlight: bool = False
    smooth: bool = False


class BackgroundSettings(Closed):
    enabled: bool = False
    fill: HexColor = "#1b1e24"
    padding: float = Field(default=0.06, ge=0, le=0.25)
    radius: int = Field(default=12, ge=0, le=48)


class TitleCard(Closed):
    id: ItemId
    at: TitleAt
    text: TitleText
    dur: TitleDur = 2.0


class Effects(Closed):
    zooms: list[Zoom] = Field(default_factory=list[Zoom], max_length=200)
    blurs: list[Blur] = Field(default_factory=list[Blur], max_length=100)
    crop: CropRect | None = None  # null shows the whole frame
    cursor: CursorSettings = Field(default_factory=CursorSettings)
    background: BackgroundSettings = Field(default_factory=BackgroundSettings)
    title_cards: list[TitleCard] = Field(default_factory=list[TitleCard], max_length=2)  # one per `at`


class _DocBody(Closed):
    """Everything in a doc except the lines, which differ between EditDoc and EditDocView."""

    model_config = ConfigDict(populate_by_name=True)

    # "schema" would shadow a BaseModel attribute, so the Python name differs from the JSON key.
    schema_version: Literal[1] = Field(default=1, alias="schema")
    clips: list[Clip] = Field(max_length=500)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    captions: CaptionSettings = Field(default_factory=CaptionSettings)
    audio: AudioSettings = Field(default_factory=AudioSettings)
    effects: Effects = Field(default_factory=Effects)


class EditDoc(_DocBody):
    """What drafts and versions store. Line audio is derived and never stored here."""

    lines: list[Line] = Field(default_factory=list[Line], max_length=1000)


class LineAudio(Closed):
    status: AudioStatus
    dur: float | None = None  # real duration when ready
    url: str | None = None
    loudness_lufs: float | None = Field(default=None, exclude=True)


class LineView(Line):
    audio: LineAudio | None = None  # null when the voice mode is not "ai"


class EditDocView(_DocBody):
    """EditDoc as read responses return it: each line carries its audio status (joined from voice clips)."""

    lines: list[LineView] = Field(default_factory=list[LineView])


# --- ops (§9). Add-ops may name their new item with `temp_id`; the write result maps it to the real id. ---


class ClipTrim(Closed):
    op: Literal["clip.trim"] = "clip.trim"
    clip_id: ItemId
    start: Seconds | None = None  # null keeps that edge
    end: Annotated[float, Field(gt=0, le=MAX_T)] | None = None


class ClipSplit(Closed):
    op: Literal["clip.split"] = "clip.split"
    clip_id: ItemId
    at: Annotated[float, Field(gt=0, le=MAX_T)]  # source seconds, strictly inside the clip
    temp_id: TempId | None = None  # names the new right-hand clip


class ClipDelete(Closed):
    op: Literal["clip.delete"] = "clip.delete"
    clip_id: ItemId


class ClipMove(Closed):
    op: Literal["clip.move"] = "clip.move"
    clip_id: ItemId
    index: int = Field(ge=0, le=500)


class ClipAdd(Closed):
    op: Literal["clip.add"] = "clip.add"
    src: SrcSpan
    index: int = Field(ge=0, le=500)
    temp_id: TempId | None = None


class ClipSpeed(Closed):
    op: Literal["clip.speed"] = "clip.speed"
    clip_id: ItemId
    speed: Speed
    freeze_s: FreezeS = 0.0


class ClipRename(Closed):
    op: Literal["clip.rename"] = "clip.rename"
    clip_id: ItemId
    label: ClipLabel  # "" clears it (the UI then shows the clip's number)


class LineSet(Closed):
    op: Literal["line.set"] = "line.set"
    line_id: ItemId
    text: Text


class LineAdd(Closed):
    op: Literal["line.add"] = "line.add"
    clip_id: ItemId
    offset: Seconds
    text: Text
    temp_id: TempId | None = None


class LineMove(Closed):
    op: Literal["line.move"] = "line.move"
    line_id: ItemId
    clip_id: ItemId
    offset: Seconds


class LineDelete(Closed):
    op: Literal["line.delete"] = "line.delete"
    line_id: ItemId


class VoiceSet(Closed):
    op: Literal["voice.set"] = "voice.set"
    mode: VoiceMode
    voice_id: VoiceId | None = None  # null keeps the current voice


class CaptionsSet(Closed):
    op: Literal["captions.set"] = "captions.set"
    enabled: bool | None = None
    style: CaptionStyle | None = None
    position: CaptionPosition | None = None


class AudioSet(Closed):
    op: Literal["audio.set"] = "audio.set"
    source_gain_db: GainDb | None = None  # null keeps that field
    narration_gain_db: GainDb | None = None
    normalize: bool | None = None


class ZoomUpsert(Closed):
    op: Literal["zoom.upsert"] = "zoom.upsert"
    id: ItemId | None = None  # null adds a new zoom
    temp_id: TempId | None = None
    src: SrcSpan
    x: Unit
    y: Unit
    scale: ZoomScale
    ease_s: EaseS = 0.4


class ZoomDelete(Closed):
    op: Literal["zoom.delete"] = "zoom.delete"
    id: ItemId


class BlurUpsert(Closed):
    op: Literal["blur.upsert"] = "blur.upsert"
    id: ItemId | None = None  # null adds a new box
    temp_id: TempId | None = None
    src: SrcSpan
    rect: Rect
    strength: BlurStrength = 0.6


class BlurDelete(Closed):
    op: Literal["blur.delete"] = "blur.delete"
    id: ItemId


class CropSet(Closed):
    op: Literal["crop.set"] = "crop.set"
    rect: CropRect | None  # null removes the crop


class CursorPatch(Closed):
    highlight: bool | None = None
    smooth: bool | None = None


class BackgroundPatch(Closed):
    enabled: bool | None = None
    fill: HexColor | None = None
    padding: float | None = Field(default=None, ge=0, le=0.25)
    radius: int | None = Field(default=None, ge=0, le=48)


class StyleSet(Closed):
    op: Literal["style.set"] = "style.set"
    cursor: CursorPatch | None = None
    background: BackgroundPatch | None = None


class TitleUpsert(Closed):
    op: Literal["title.upsert"] = "title.upsert"
    id: ItemId | None = None  # null adds a new card
    temp_id: TempId | None = None
    at: TitleAt
    text: TitleText
    dur: TitleDur = 2.0


class TitleDelete(Closed):
    op: Literal["title.delete"] = "title.delete"
    id: ItemId


Op = Annotated[
    ClipTrim
    | ClipSplit
    | ClipDelete
    | ClipMove
    | ClipAdd
    | ClipSpeed
    | ClipRename
    | LineSet
    | LineAdd
    | LineMove
    | LineDelete
    | VoiceSet
    | CaptionsSet
    | AudioSet
    | ZoomUpsert
    | ZoomDelete
    | BlurUpsert
    | BlurDelete
    | CropSet
    | StyleSet
    | TitleUpsert
    | TitleDelete,
    Field(discriminator="op"),
]


# --- issues (§9): advisory findings, computed by code from the whole doc, never a gate. ---

IssueSeverity = Literal["error", "warning", "info"]
# Mechanical rules only (CLAUDE.md: the agent makes judgment calls; code reports facts).
IssueRule = Literal[
    "line_overrun",  # narration runs past its clip's end, so the clip holds its last frame
    "line_past_clip",  # a line starts after its clip ends
    "audio_pending",  # narration audio is still being made; export waits for it
    "audio_failed",  # narration audio failed; re-saving the line retries
    "zoom_unused",  # a zoom's source range is in no clip, so it never shows
    "blur_unused",  # a blur's source range is in no clip, so it never shows
    "clip_short",  # a clip is under 0.3 s of output
]


class Issue(ApiModel):
    rule: IssueRule
    severity: IssueSeverity
    message: str  # names the fix in words, e.g. "shorten the line or slow clip 2"
    ids: list[str]  # the doc items involved, first one primary
    src: tuple[float, float] | None = None
    out: tuple[float, float] | None = None
    fix: list[Op] | None = None  # ops that resolve it in one PATCH, when code knows a safe fix


# --- PlaybackPlan (§10, §15): computed server-side from the doc; preview and render share it. ---


class PlaybackUnit(ApiModel):
    clip_id: str
    src: tuple[float, float]
    speed: float
    freeze_s: float
    # Narration longer than its clip holds the clip's last frame (§7); shown on the timeline as "held".
    hold_s: float = 0.0
    out_start: float
    out_end: float  # = out_start + (src length / speed) + freeze_s + hold_s


class PlaybackLine(ApiModel):
    line_id: str
    out_start: float
    audio_url: str | None = None
    dur: float | None = None  # real when audio is ready, else words / the voice's measured wps
    gain: float = 1.0  # bounded loudness correction; playback.audio.narration_gain carries user gain


class PlaybackCaption(ApiModel):
    out_start: float
    out_end: float
    text: str


class PlaybackZoom(ApiModel):
    id: str
    out_start: float
    out_end: float
    x: float
    y: float
    scale: float
    ease_s: float


class PlaybackBlur(ApiModel):
    """One blur box for one output span (a blur that crosses a cut appears once per unit it shows in)."""

    id: str
    out_start: float
    out_end: float
    rect: Rect
    strength: float


class PlaybackClick(ApiModel):
    out_t: float
    x: float
    y: float
    source: ClickSource


class PlaybackTitleCard(ApiModel):
    id: str
    at: TitleAt
    text: str
    out_start: float
    out_end: float


class PlaybackAudio(ApiModel):
    """Linear gains to apply while playing; normalize is already folded in from measured loudness."""

    source_gain: float
    narration_gain: float


class PlaybackEffects(ApiModel):
    zooms: list[PlaybackZoom]
    blurs: list[PlaybackBlur]
    crop: CropRect | None
    cursor: CursorSettings
    background: BackgroundSettings
    title_cards: list[PlaybackTitleCard]
    clicks: list[PlaybackClick]
    model: EffectModel  # easing, caption styles, blur and title-card layout, defined once (effects.py)


class PlaybackPlan(ApiModel):
    mezz_url: str
    duration: float  # output seconds, title cards included
    units: list[PlaybackUnit]
    lines: list[PlaybackLine]
    captions: list[PlaybackCaption]
    audio: PlaybackAudio
    effects: PlaybackEffects


class SourceMedia(ApiModel):
    duration: float
    w: int
    h: int
    poster_url: str | None = None
    loudness_lufs: float | None = None  # integrated loudness measured at preprocess; null when silent


class VoiceProgress(ApiModel):
    lines_ready: int
    lines_pending: int
    lines_failed: int


class MediaView(ApiModel):
    source: SourceMedia
    voice: VoiceProgress
