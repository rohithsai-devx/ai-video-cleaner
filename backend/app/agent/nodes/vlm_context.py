"""One describe per segment whose frames changed or that has speech. Segments whose frames did not
change and in which nothing was said are labelled in code (unchanged_context); every other idle
verdict is the analyst's.

Anchored AI narration: after a non-idle segment is described, one more call names the moments code
found in it (``anchoring.segment_candidates``): a focused prompt with a before/after frame pair per
candidate, kept apart from the describe call so that call and its frames stay as they were.
"""

import json
import logging
from functools import partial
from typing import Any

from langgraph.runtime import Runtime
from pydantic import BaseModel

from app.agent.prompts import NAME_MOMENTS, VIDEO_SUMMARY, VLM_CONTEXT
from app.agent.revise import call_with_repair, complete_with_repair, repair_feedback
from app.agent.state import Ctx, make_call
from app.contracts.pipeline import AgentState, Event, Keyframe, SegContext, Segment, VideoSummary
from app.providers.errors import ProviderError
from app.runs.anchoring import name_frames, segment_candidates
from app.runs.checks import MAX_SPEED
from app.runs.packet import context_idle
from app.shared.config import get_settings

log = logging.getLogger(__name__)

MAX_FRAMES = 6  # per describe call: the first and last, then the highest-diff of the rest
# A segment skips the analyst only when every keyframe it owns differs from the one before by at
# most this much. Still frames measure about 2e-5, so this is just above encoder noise. Frames are
# sampled about once a second, so a change that comes and goes between two samples can be missed.
NOISE_FLOOR = 1e-4
STORY_LINES = 2  # the rolling story keeps only the most recently described segments
STORY_CHARS = 400  # so long recordings do not inflate the prompt
MAX_SUMMARY_WORDS = 40  # mechanical caps: a model cannot be trusted to respect a length
MAX_SUMMARY_CHARS = 300


def select_frames(frame_ids: list[str], frames: dict[str, Keyframe], limit: int = MAX_FRAMES) -> list[str]:
    """At most ``limit`` frame ids in time order: always the first and last, then the highest-diff
    of the rest. Fewer frames than ``limit`` all pass through, as before."""
    ordered = sorted((fid for fid in frame_ids if fid in frames), key=lambda fid: frames[fid].t)
    if len(ordered) <= limit:
        return ordered
    rest = sorted(ordered[1:-1], key=lambda fid: frames[fid].diff, reverse=True)[: limit - 2]
    return [ordered[0], *sorted(rest, key=lambda fid: frames[fid].t), ordered[-1]]


def story_line(seg: Segment, described: SegContext, spoken: str) -> str:
    """One compact line of what a segment was, did and said, for the next call's continuity."""
    did = "; ".join(described.actions[:2])
    said = " ".join(spoken.split()[:12])
    return f"{seg.seg_id} {seg.start}-{seg.end}s: {described.label}; did: {did}; said: {said}"


def clamp_summary(text: str) -> str:
    """Normalise whitespace and keep at most MAX_SUMMARY_WORDS words / MAX_SUMMARY_CHARS characters."""
    return " ".join(text.split()[:MAX_SUMMARY_WORDS])[:MAX_SUMMARY_CHARS]


def unchanged(seg: Segment, frames: dict[str, Keyframe]) -> bool:
    """True when no owned keyframe changed past NOISE_FLOOR. A segment that owns no keyframes keeps
    the pixel flag (there is nothing to measure or to show the analyst)."""
    owned = [frames[fid] for fid in seg.frame_ids if fid in frames]
    if not owned:
        return not seg.active
    return all(frame.diff <= NOISE_FLOOR for frame in owned)


def unchanged_context(seg: Segment) -> SegContext:
    """The context of a segment the analyst never saw: idle, and free to shrink to nothing."""
    length = max(0.0, seg.end - seg.start)
    return SegContext(
        seg_id=seg.seg_id,
        label="idle",
        reasoning="Static.",
        cuttable=True,
        min_dur=0.0,
        max_dur=length,
        max_speed=MAX_SPEED,
        by="code",
        idle=True,
    )


class NamedEvent(BaseModel):
    t: float
    what: str
    narratable: bool


class NamedEvents(BaseModel):
    events: list[NamedEvent]


def naming_parts(
    ctx: SegContext,
    times: list[float],
    keyframes: list[Keyframe],
    seg: Segment,
    previous_kept_end: float | None,
) -> list[dict[str, str]]:
    """The naming call's content: the analyst's reading, then a labelled frame pair per candidate."""
    parts: list[dict[str, str]] = [
        {
            "text": f"ANALYST LABEL: {ctx.label}\nSCREEN TEXT: {json.dumps(ctx.screen_text)}\n"
            f"CANDIDATE TIMES: {json.dumps(times)}"
        }
    ]
    for t in times:
        before, after = name_frames(t, keyframes, seg, previous_kept_end)
        if before is None:
            parts.append({"text": f"Candidate t={t}: no frame before (the start of the video)"})
        else:
            parts.append({"text": f"Candidate t={t}: before (frame at {before.t:g} s)"})
            parts.append({"frame": before.uri})
        parts.append({"text": f"Candidate t={t}: after (frame at {after.t:g} s)"})
        parts.append({"frame": after.uri})
    return parts


def kept_events(times: list[float], named: list[NamedEvent]) -> list[Event]:
    """Only offered times (exact, to the hundredth), only narratable ones, one per time, in order."""
    offered = {round(t, 2) for t in times}
    out: dict[float, Event] = {}
    for event in named:
        t = round(event.t, 2)
        if t in offered and t not in out and event.narratable and event.what.strip():
            out[t] = Event(t=t, what=event.what.strip())
    return [out[t] for t in sorted(out)]


def name_moments(
    state: AgentState,
    runtime: Runtime[Ctx],
    seg: Segment,
    ctx: SegContext,
    previous_kept_end: float | None,
) -> list[Event]:
    """The narratable moments of one described segment; [] when there are none or the call fails.

    Never raises: without moments a block is narrated with one clip, as before.
    """
    times = segment_candidates(seg, ctx, state.pre.keyframes)
    if not times:
        return []
    parts = naming_parts(ctx, times, list(state.pre.keyframes), seg, previous_kept_end)
    call = make_call(runtime.context.workspace_id, state.run_id, "vlm_moments")
    bundle = runtime.context.bundle
    try:
        named = call_with_repair(
            call.stage,
            lambda error: bundle.see(
                call,
                NAME_MOMENTS + ("\n\n" + repair_feedback(error, "NamedEvents") if error else ""),
                parts,
                NamedEvents,
            ),
            runtime.context.max_attempts,
        )
    except ProviderError:
        log.warning("naming moments failed for run %s segment %s", state.run_id, seg.seg_id, exc_info=True)
        return []
    return kept_events(times, named.events)


def anchored(state: AgentState) -> bool:
    """Whether this run names moments and writes lines: AI voice with anchored narration on."""
    return state.voice == "ai" and get_settings().anchored_narration


def vlm_context(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    frames = {frame.frame_id: frame for frame in state.pre.keyframes}
    contexts: list[SegContext] = []
    lines: list[str] = []  # one story_line per described segment; the rolling story reads its tail
    naming = anchored(state)
    previous_kept_end: float | None = None  # where the last non-idle segment ends: the viewer's "before"
    for seg in state.pre.segments:
        spoken = " ".join(word.w for word in state.pre.words if seg.start <= word.start < seg.end)
        # A still segment with speech goes to the analyst: whether it matters is its call, not code's.
        if unchanged(seg, frames) and not spoken:
            contexts.append(unchanged_context(seg))
            continue
        uris = [frames[fid].uri for fid in select_frames(seg.frame_ids, frames)]
        hints: dict[str, Any] = {"seg_id": seg.seg_id, "start": seg.start, "end": seg.end}
        if lines:
            hints["story"] = "\n".join(lines[-STORY_LINES:])[-STORY_CHARS:]
        call = make_call(runtime.context.workspace_id, state.run_id, "vlm_context")
        describe = partial(runtime.context.bundle.describe, call, uris, spoken, hints)
        described = call_with_repair(
            call.stage,
            lambda error, describe=describe: describe(
                instructions=VLM_CONTEXT.format(max_speed=MAX_SPEED)
                + ("\n\n" + repair_feedback(error, "SegContext") if error else "")
            ),
            runtime.context.max_attempts,
        )
        described = described.model_copy(update={"seg_id": seg.seg_id, "by": "vlm", "events": []})
        if naming and not context_idle(described):
            described.events = name_moments(state, runtime, seg, described, previous_kept_end)
        if not context_idle(described):
            previous_kept_end = seg.end
        contexts.append(described)
        lines.append(story_line(seg, described, spoken))
    return {"seg_contexts": contexts, **_summary(state, lines, runtime)}


def _summary(state: AgentState, lines: list[str], runtime: Runtime[Ctx]) -> dict[str, Any]:
    """One text call for the whole video, after the last describe. Never raises: without a summary
    the writer already works, so a failed call degrades to a flag and an empty string."""
    if not lines or state.summary:  # nothing described, or a stored summary is reused: no call
        return {}
    call = make_call(runtime.context.workspace_id, state.run_id, "vlm_context_summary")
    messages = [
        {"role": "system", "content": VIDEO_SUMMARY},
        {"role": "user", "content": json.dumps({"intent": state.intent, "segments": lines})},
    ]
    try:
        out = complete_with_repair(
            runtime.context.bundle, call, messages, VideoSummary, runtime.context.max_attempts
        )
    except ProviderError:
        return {"summary": "", "flags": ["summary_failed"]}
    return {"summary": clamp_summary(out.summary)}
