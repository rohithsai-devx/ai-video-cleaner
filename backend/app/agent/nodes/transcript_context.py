"""One structured call over the timed words."""

import json
from typing import Any

from langgraph.runtime import Runtime

from app.agent.prompts import TRANSCRIPT_CONTEXT
from app.agent.revise import NodeSpec, TranscriptPatch, merge_transcript, run_node
from app.agent.state import Ctx
from app.contracts.pipeline import AgentState, TranscriptContext


def _allowed(state: AgentState) -> list[str]:
    allowed_drop_kinds: list[str] = []
    if state.fix_options.filler:
        allowed_drop_kinds.append("filler")
    if state.fix_options.retakes:
        allowed_drop_kinds.extend(("false_start", "retake"))
    return allowed_drop_kinds


def _task(state: AgentState) -> str:
    allowed_drop_kinds = _allowed(state)
    user_message = {
        "words": [word.model_dump(mode="json") for word in state.pre.words],
        "allowed_drop_kinds": allowed_drop_kinds,
    }
    return json.dumps(user_message)


def _goal(state: AgentState) -> str:
    return TRANSCRIPT_CONTEXT.format(allowed_drop_kinds=", ".join(_allowed(state)) or "none")


TRANSCRIPT_CONTEXT_NODE = NodeSpec(
    name="transcript_context",
    schema_=TranscriptContext,
    patch=TranscriptPatch,
    goal=_goal,
    task=_task,
    merge=merge_transcript,
)


def transcript_context(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    if not state.pre.words:
        # Nothing was said: no steps, key terms, or drops to find, and no call to make.
        return {"transcript_ctx": TranscriptContext(steps=[], key_terms=[], drops=[])}
    return {"transcript_ctx": run_node(TRANSCRIPT_CONTEXT_NODE, state, runtime)}
