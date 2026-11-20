"""One describe per segment whose frames changed. Segments whose frames did not change are labelled
in code (unchanged_context); every other idle verdict is the analyst's."""

import json
from functools import partial
from typing import Any

from langgraph.runtime import Runtime

from app.agent.prompts import VIDEO_SUMMARY, VLM_CONTEXT
from app.agent.revise import call_with_repair, complete_with_repair, repair_feedback
from app.agent.state import Ctx, make_call
from app.contracts.pipeline import AgentState, Keyframe, SegContext, Segment, VideoSummary
from app.providers.errors import ProviderError
from app.runs.checks import MAX_SPEED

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


def vlm_context(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    frames = {frame.frame_id: frame for frame in state.pre.keyframes}
    contexts: list[SegContext] = []
    lines: list[str] = []  # one story_line per described segment; the rolling story reads its tail
    for seg in state.pre.segments:
        if unchanged(seg, frames):
            contexts.append(unchanged_context(seg))
            continue
        uris = [frames[fid].uri for fid in select_frames(seg.frame_ids, frames)]
        spoken = " ".join(word.w for word in state.pre.words if seg.start <= word.start < seg.end)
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
        contexts.append(described.model_copy(update={"seg_id": seg.seg_id, "by": "vlm"}))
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
