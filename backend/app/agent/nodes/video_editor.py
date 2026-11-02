"""One structured call that writes the edit plan. Frame scores come from the recording."""

import json
from typing import Any

from langgraph.runtime import Runtime

from app.agent.prompts import VIDEO_EDITOR
from app.agent.state import Ctx, make_call
from app.agent.tools.compare_frames import compare_frames
from app.contracts.pipeline import AgentState, EditPlan
from app.runs.checks import MAX_SPEED


def video_editor(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    # complete() returns the schema, so the node reads scores itself. A tool-call loop waits on a
    # client that can hand tool calls back; the scores travel in the body, so no tool is offered.
    scores = compare_frames(state.pre.keyframes)
    contexts = {ctx.seg_id: ctx for ctx in state.seg_contexts}
    body = {
        "voice": state.voice,
        "script": None if state.script is None else state.script.model_dump(mode="json"),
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
        "feedback": state.feedback.get("video_editor", []),
        "frames": scores,
        "allowed": {
            "cut_idle_segments": state.fix_options.pauses,
            "speed": state.fix_options.slow_parts,
        },
    }
    plan = runtime.context.bundle.complete(
        make_call(runtime.context.workspace_id, state.run_id, "video_editor"),
        [
            {"role": "system", "content": VIDEO_EDITOR.format(max_speed=MAX_SPEED)},
            {"role": "user", "content": json.dumps(body)},
        ],
        EditPlan,
    )
    return {"edit_plan": plan}
