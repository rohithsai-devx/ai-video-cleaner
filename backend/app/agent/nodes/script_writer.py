"""One structured call that writes the cleaned blocks from the scene packet.

AI voice is spoken here, so the script stage is judged on measured seconds, not a word estimate.
"""

import json
from collections.abc import Callable
from typing import Any

from langgraph.runtime import Runtime

from app.agent.prompts import SCRIPT_WRITER_AI, SCRIPT_WRITER_NO_SPEECH, SCRIPT_WRITER_ORIGINAL
from app.agent.revise import NodeSpec, ScriptPatch, merge_script, run_node
from app.agent.state import Ctx
from app.contracts.pipeline import AgentState, Script
from app.runs.checks import estimate_script, matching_clips
from app.runs.packet import packet_for, render_scenes


def _task(state: AgentState) -> str:
    body = {
        "voice": state.voice,
        "scenes": render_scenes(packet_for(state)),
        "key_terms": [] if state.transcript_ctx is None else state.transcript_ctx.key_terms,
    }
    return json.dumps(body)


def _goal(state: AgentState) -> str:
    # With no speech there is nothing to clean, so the writer narrates from the screen (AI voice).
    prompt = SCRIPT_WRITER_ORIGINAL if state.voice == "original" and state.pre.words else SCRIPT_WRITER_AI
    system = prompt.format(voice_wps=state.voice_wps)
    if not state.pre.words:
        system += SCRIPT_WRITER_NO_SPEECH
    return system


SCRIPT_WRITER = NodeSpec(
    name="script_writer", schema_=Script, patch=ScriptPatch, goal=_goal, task=_task, merge=merge_script
)


def _spoken(state: AgentState, script: Script, speak: Callable[[str], float]) -> dict[str, float]:
    """Measured seconds per line. A line whose text did not change keeps its length, unspoken."""
    kept = {} if state.script is None else matching_clips(state.script, script, state.clip_seconds) or {}
    return {
        block.block_id: kept[block.block_id] if block.block_id in kept else float(speak(block.text))
        for block in script.blocks
    }


def script_writer(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    script = run_node(SCRIPT_WRITER, state, runtime)
    assert isinstance(script, Script)
    out: dict[str, Any] = {"script": estimate_script(script, state.voice_wps)}
    speak = runtime.context.speak
    if state.voice == "ai" and speak is not None:
        out["clip_seconds"] = _spoken(state, script, speak)
    return out
