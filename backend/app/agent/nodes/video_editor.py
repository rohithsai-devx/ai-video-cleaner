"""One structured call that writes the edit plan. AI voice is spoken first, so the plan fits the clip."""

import json
from typing import Any

from langgraph.runtime import Runtime

from app.agent.prompts import VIDEO_EDITOR
from app.agent.revise import NodeSpec, PlanPatch, merge_plan, run_node
from app.agent.state import Ctx
from app.agent.tools.compare_frames import compare_frames
from app.contracts.pipeline import AgentState, EditPlan
from app.runs.checks import MAX_SPEED
from app.runs.packet import packet_for, render_scenes


def _task(state: AgentState) -> str:
    # complete() returns the schema, so the node reads scores itself. A tool-call loop waits on a
    # client that can hand tool calls back; the scores travel in the body, so no tool is offered.
    scores = compare_frames(state.pre.keyframes)
    contexts = {ctx.seg_id: ctx for ctx in state.seg_contexts}
    body = {
        "voice": state.voice,
        "script": None if state.script is None else state.script.model_dump(mode="json"),
        "scenes": render_scenes(packet_for(state), ("said", "did", "limits")),
        "segments": [
            {
                "seg_id": seg.seg_id,
                "span": [seg.start, seg.end],
                **(
                    contexts[seg.seg_id].model_dump(
                        mode="json",
                        include={"label", "cuttable", "min_dur", "max_dur", "max_speed", "must_keep"},
                    )
                    if seg.seg_id in contexts
                    else {}
                ),
            }
            for seg in state.pre.segments
        ],
        "drops": []
        if state.transcript_ctx is None
        else [drop.model_dump(mode="json") for drop in state.transcript_ctx.drops],
        "frames": scores,
        "allowed": {
            "cut_idle_segments": state.fix_options.pauses,
            "speed": state.fix_options.slow_parts,
        },
    }
    if state.clip_seconds:
        body["narration_s"] = state.clip_seconds
    return json.dumps(body)


VIDEO_EDITOR_NODE = NodeSpec(
    name="video_editor",
    schema_=EditPlan,
    patch=PlanPatch,
    goal=lambda _state: VIDEO_EDITOR.format(max_speed=MAX_SPEED),
    task=_task,
    merge=merge_plan,
)


def _spoken(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, float]:
    """Measured seconds for each AI line. The store reuses a wav whose text did not change."""
    speak = runtime.context.speak
    if state.voice != "ai" or speak is None or state.script is None:
        return dict(state.clip_seconds)
    return {block.block_id: float(speak(block.text)) for block in state.script.blocks}


def video_editor(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    clips = _spoken(state, runtime)
    state = state.model_copy(update={"clip_seconds": clips})
    return {"edit_plan": run_node(VIDEO_EDITOR_NODE, state, runtime), "clip_seconds": clips}
