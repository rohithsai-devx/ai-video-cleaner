"""Join speech and screen context into time-aligned scenes for prompts and checks."""

from collections.abc import Iterable, Sequence
from typing import Literal

from pydantic import BaseModel

from app.contracts.pipeline import (
    AgentState,
    Drop,
    PreprocessResult,
    SegContext,
    Segment,
    Span,
    Step,
    TranscriptContext,
    Word,
)

TRUST_ORDER = (
    "How to weigh the scenes: SAID is what the speaker meant and has the highest authority. "
    "DID and ON SCREEN are a reading of the screen: usually right, but they may miss things. "
    "LIMITS are exact numbers from code. PACE is a soft guide for the voice's length."
)

SceneField = Literal["said", "did", "on_screen", "new_here", "limits"]
ALL_FIELDS: tuple[SceneField, ...] = ("said", "did", "on_screen", "new_here", "limits")


class SceneSpeech(BaseModel):  # from STT; the speaker's intent
    text: str  # the scene's words in order, drops removed
    removed: list[str] = []  # the dropped words, shown so the model does not restore them


class SceneScreen(BaseModel):  # from the VLM; a reading of the pixels
    label: str = ""
    actions: list[str] = []
    headings: list[str] = []
    screen_text: list[str] = []
    new_text: list[str] = []  # on-screen text first seen in this scene (chrome removed)


class SceneLimits(BaseModel):  # from code; exact
    plays: Span  # min_dur..max_dur the picture can run
    narration: Span  # the picture AI voice can fill (0..0 for an idle scene the editor cuts)
    must_keep: list[Span] = []
    idle: bool


class Scene(BaseModel):
    seg_id: str
    at: Span
    step: str | None  # title of the transcript step containing the scene's start
    speech: SceneSpeech | None  # None when nothing was said in the scene
    screen: SceneScreen
    limits: SceneLimits


class ScenePacket(list[Scene]):
    """The scenes in time order plus the run's intent and summary.

    A list subclass so every existing reader (checks, scenes_in, slicing) keeps working unchanged;
    render_scenes is the only reader of ``intent`` and ``summary``.
    """

    def __init__(self, scenes: Iterable[Scene] = (), intent: str = "", summary: str = "") -> None:
        super().__init__(scenes)
        self.intent = intent
        self.summary = summary


def build_packet(
    pre: PreprocessResult,
    seg_contexts: Sequence[SegContext],
    transcript_ctx: TranscriptContext | None,
    intent: str | None = None,
    summary: str | None = None,
    *,
    pauses: bool = True,
) -> ScenePacket:
    """One Scene per preprocessing segment, in time order, with the run's intent and summary if any."""
    contexts = {ctx.seg_id: ctx for ctx in seg_contexts}
    segments = sorted(pre.segments, key=lambda s: s.start)
    drops = transcript_ctx.drops if transcript_ctx else []
    steps = transcript_ctx.steps if transcript_ctx else []
    chrome = _chrome(segments, contexts)
    seen: set[str] = set()
    scenes: list[Scene] = []
    for index, seg in enumerate(segments):
        last = index == len(segments) - 1
        ctx = contexts.get(seg.seg_id)
        words = [w for w in pre.words if seg.start <= w.start < seg.end or (last and w.start == seg.end)]
        screen_text = [t for t in (ctx.screen_text if ctx else []) if _norm(t) not in chrome]
        new_text = [t for t in screen_text if _norm(t) not in seen]
        seen.update(_norm(t) for t in screen_text)
        scenes.append(
            Scene(
                seg_id=seg.seg_id,
                at=(seg.start, seg.end),
                step=_step_at(steps, seg.start),
                speech=_speech(words, drops),
                screen=SceneScreen(
                    label=ctx.label if ctx else "",
                    actions=list(ctx.actions) if ctx else [],
                    headings=list(ctx.headings) if ctx else [],
                    screen_text=screen_text,
                    new_text=new_text,
                ),
                limits=_limits(seg, ctx, pauses=pauses),
            )
        )
    return ScenePacket(scenes, intent=(intent or "").strip(), summary=(summary or "").strip())


def packet_for(state: AgentState) -> ScenePacket:
    return build_packet(
        state.pre,
        state.seg_contexts,
        state.transcript_ctx,
        state.intent,
        state.summary,
        pauses=state.fix_options.pauses,
    )


def scenes_in(scenes: Sequence[Scene], seg_ids: Iterable[str]) -> list[Scene]:
    wanted = set(seg_ids)
    return [scene for scene in scenes if scene.seg_id in wanted]


def render_scenes(scenes: Sequence[Scene], fields: Sequence[SceneField] = ALL_FIELDS) -> str:
    """Labelled text for prompts, one section per scene (not raw JSON).

    A non-empty packet intent or summary is emitted as one block above the first scene; without them
    the output is byte-identical to the original rendering (golden tests and prompt caches depend
    on that).
    """
    budgets: dict[str | None, float] = {}
    for scene in scenes:
        budgets[scene.step] = budgets.get(scene.step, 0.0) + scene.limits.narration[1]
    body = "\n".join(
        _render(index, scene, fields, budgets[scene.step] if scene.step else scene.limits.narration[1])
        for index, scene in enumerate(scenes, start=1)
    )
    packet = scenes if isinstance(scenes, ScenePacket) else None
    head = ""
    if packet is not None and packet.intent:
        head += f"INTENT (in the maker's words): {packet.intent}\n"
    if packet is not None and packet.summary:
        head += f"SUMMARY (what this video shows): {packet.summary}\n"
    if not head:
        return body
    return head + body


def _render(number: int, scene: Scene, fields: Sequence[SceneField], budget: float) -> str:
    head = (
        f"SCENE {number} · {_clock(scene.at[0])}–{_clock(scene.at[1])}"
        f" · seg_id={scene.seg_id} · source={scene.at[0]:.3f}–{scene.at[1]:.3f} s"
    )
    if scene.limits.idle:
        # The picture is cut, but what was said stays visible: the writer may carry it into a
        # neighbouring block. An idle scene with no speech renders as one line, as before.
        idle = [f"{head} · IDLE (will be cut)"]
        if "said" in fields and scene.speech is not None:
            idle += _said(scene.speech)
        return "\n".join(idle)
    if scene.step:
        head += f' · step "{scene.step}"'
    lines = [head]
    if "said" in fields:
        lines += _said(scene.speech) if scene.speech is not None else ["  SAID: nothing"]
    if "did" in fields and scene.screen.actions:
        lines.append(f"  DID (from the screen): {' → '.join(scene.screen.actions)}")
    if "on_screen" in fields:
        shown = _unique([*scene.screen.headings, *scene.screen.screen_text])
        if shown:
            lines.append(f"  ON SCREEN: {' · '.join(shown)}")
    if "new_here" in fields and scene.screen.new_text:
        lines.append(f"  NEW HERE: {' · '.join(scene.screen.new_text)}")
    if "limits" in fields:
        limits = scene.limits
        text = f"  LIMITS: picture {_secs(limits.plays[0])}–{_secs(limits.plays[1])} s"
        if limits.must_keep:
            text += " · must keep " + ", ".join(f"{_clock(a)}–{_clock(b)}" for a, b in limits.must_keep)
        lines.append(text)
        about = _secs(limits.narration[1])
        lines.append(f"  PACE (soft): about {about} s of picture; section budget {_secs(budget)} s")
    return "\n".join(lines)


def _said(speech: SceneSpeech) -> list[str]:
    lines = [f'  SAID (speaker, highest authority): "{speech.text}"']
    if speech.removed:
        lines.append(f'    removed as filler: "{" · ".join(speech.removed)}"')
    return lines


def _speech(words: Sequence[Word], drops: Sequence[Drop]) -> SceneSpeech | None:
    if not words:
        return None
    kept = [w.w for w in words if not _in_drop(w, drops)]
    removed = [w.w for w in words if _in_drop(w, drops)]
    return SceneSpeech(text=" ".join(kept), removed=removed)


def _in_drop(word: Word, drops: Sequence[Drop]) -> bool:
    return any(d.span[0] <= word.start < d.span[1] for d in drops)


def is_idle(seg: Segment, ctx: SegContext | None) -> bool:
    """Whether nothing the viewer needs happens in this segment. The analyst's verdict when it gave
    one; an older row without it is idle exactly when code labelled it; with no context at all, the
    pixel flag decides, as before the verdict existed."""
    if ctx is None:
        return not seg.active
    return context_idle(ctx)


def context_idle(ctx: SegContext) -> bool:
    """``is_idle`` for a segment whose context is known: the analyst's verdict, else code's label."""
    if ctx.idle is not None:
        return ctx.idle
    return ctx.by == "code"


def _limits(seg: Segment, ctx: SegContext | None, *, pauses: bool = True) -> SceneLimits:
    length = round(seg.end - seg.start, 3)
    plays: Span = (ctx.min_dur, ctx.max_dur) if ctx else (length, length)
    idle = is_idle(seg, ctx)
    if idle and pauses:
        narration: Span = (0.0, 0.0)
    elif idle:
        narration = (length, length)
    else:
        narration = plays
    return SceneLimits(
        plays=plays,
        narration=narration,
        must_keep=list(ctx.must_keep) if ctx else [],
        idle=idle,
    )


def _step_at(steps: Sequence[Step], t: float) -> str | None:
    for step in steps:
        if step.span[0] <= t < step.span[1]:
            return step.title or step.summary
    return None


def _chrome(segments: Sequence[Segment], contexts: dict[str, SegContext]) -> set[str]:
    """Text present in every non-idle scene is browser/app chrome, not content."""
    busy = [contexts.get(s.seg_id) for s in segments if not is_idle(s, contexts.get(s.seg_id))]
    texts = [{_norm(t) for t in ctx.screen_text} for ctx in busy if ctx is not None]
    if len(texts) < 2:
        return set()
    return set.intersection(*texts)


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if _norm(item) not in seen:
            seen.add(_norm(item))
            out.append(item)
    return out


def _clock(t: float) -> str:
    whole = int(t)
    return f"{whole // 60}:{whole % 60:02d}"


def _secs(t: float) -> str:
    return f"{t:.1f}"


__all__ = [
    "ALL_FIELDS",
    "TRUST_ORDER",
    "Scene",
    "SceneField",
    "SceneLimits",
    "SceneScreen",
    "SceneSpeech",
    "ScenePacket",
    "build_packet",
    "packet_for",
    "render_scenes",
    "scenes_in",
]
