"""Offer the viewer choices that require their judgment."""

import json
from typing import Any
from uuid import uuid4

from langgraph.runtime import Runtime
from pydantic import BaseModel

from app.agent.prompts import SPOT_WRITER
from app.agent.revise import NodeSpec, replace, run_node
from app.agent.state import Ctx
from app.contracts.pipeline import (
    KEEP_AS_IS,
    AgentState,
    BlockPatch,
    EditPlan,
    EDLEntryPatch,
    Fix,
    FixPatch,
    Script,
    Spot,
    TranscriptContext,
)
from app.providers.errors import NodeRetriesExhausted
from app.runs.checks import (
    MAX_SPEED,
    SOFT_CHECKS,
    VOICE_WPS,
    _contains_internal_copy,
    matching_clips,
    recheck,
)
from app.runs.packet import packet_for, render_scenes


class FixIdea(BaseModel):
    label: str
    patch: FixPatch


class SpotIdea(BaseModel):
    span: tuple[float, float]
    question: str
    fixes: list[FixIdea]


class SpotIdeas(BaseModel):
    spots: list[SpotIdea]


def _valid_entry(entry: EDLEntryPatch, known: set[str]) -> bool:
    return entry.seg_id in known and 0 < entry.speed <= MAX_SPEED


def _valid_block(block: BlockPatch, known: set[str]) -> bool:
    return block.block_id in known


def _open_pairs(state: AgentState, script: Script, plan: EditPlan) -> set[tuple[str, str]]:
    """Failing (check.name, issue.where) pairs of a draft, judged exactly as a saved edit is.

    A spot fix is what the viewer chooses, so the draft is rechecked with ``source="user"`` and
    the review API's word rate: the same numbers review.save_edit stores when the fix is picked.
    Pure code: no model, no I/O.
    """
    checks = recheck(
        script,
        plan,
        state.seg_contexts,
        state.transcript_ctx or TranscriptContext(steps=[], key_terms=[], drops=[]),
        state.pre.words,
        state.pre.segments,
        state.pre.duration,
        state.voice,
        VOICE_WPS,
        state.fix_options,
        "user",
        for_review=True,
        clip_seconds=None
        if state.script is None
        else matching_clips(state.script, script, state.clip_seconds),
    )
    return {
        (check.name, issue.where)
        for check in checks
        if not check.passed and check.name not in SOFT_CHECKS
        for issue in check.issues
    }


def _with_patch(state: AgentState, patch: FixPatch) -> tuple[Script, EditPlan]:
    """The draft a chosen fix would save: the patched block text or entry action and speed, on copies."""
    assert state.script is not None and state.edit_plan is not None
    if patch.keeps:
        return state.script, state.edit_plan
    if patch.block is not None:
        blocks = [
            block.model_copy(update={"text": patch.block.text})
            if block.block_id == patch.block.block_id
            else block
            for block in state.script.blocks
        ]
        return state.script.model_copy(update={"blocks": blocks}), state.edit_plan
    assert patch.entry is not None
    entries = [
        entry.model_copy(update={"action": patch.entry.action, "speed": patch.entry.speed})
        if entry.seg_id == patch.entry.seg_id
        else entry
        for entry in state.edit_plan.entries
    ]
    return state.script, state.edit_plan.model_copy(update={"entries": entries})


def _spots(state: AgentState, ideas: SpotIdeas) -> list[Spot]:
    if state.script is None or state.edit_plan is None:
        return []
    seg_ids = {entry.seg_id for entry in state.edit_plan.entries}
    block_ids = {block.block_id for block in state.script.blocks}
    base = _open_pairs(state, state.script, state.edit_plan)  # once per call, not once per fix
    result: list[Spot] = []
    for idea in ideas.spots:
        if _contains_internal_copy(idea.question):
            continue
        fixes: list[Fix] = []
        for fix in idea.fixes:
            if _contains_internal_copy(fix.label):
                continue
            patch = fix.patch
            if patch.keeps:
                if not any(f.patch.keeps for f in fixes):  # one "Keep as is" per question
                    fixes.append(Fix(fix_id=str(uuid4()), label=fix.label or KEEP_AS_IS, patch=patch))
                continue
            if patch.entry is not None and not _valid_entry(patch.entry, seg_ids):
                continue
            if patch.block is not None and not _valid_block(patch.block, block_ids):
                continue
            script, plan = _with_patch(state, patch)
            if _open_pairs(state, script, plan) - base:
                continue  # the fix would open an issue the draft does not already have
            fixes.append(Fix(fix_id=str(uuid4()), label=fix.label, patch=patch))
        if all(fix.patch.keeps for fix in fixes):
            continue  # nothing to choose between
        if not any(fix.patch.keeps for fix in fixes):
            # Every question can be answered "leave it": code adds the choice the model left out,
            # last and marked, so approve never picks it as the default.
            fixes.append(Fix(fix_id=str(uuid4()), label=KEEP_AS_IS, patch=FixPatch(), by="code"))
        result.append(
            Spot(
                spot_id=str(uuid4()),
                span=idea.span,
                question=idea.question,
                fixes=fixes,
            )
        )
    return result


def _task(state: AgentState) -> str:
    assert state.script is not None and state.edit_plan is not None
    body = {
        "script": state.script.model_dump(mode="json"),
        "edit_plan": state.edit_plan.model_dump(mode="json"),
        "segments": [{"seg_id": context.seg_id, "label": context.label} for context in state.seg_contexts],
        "scenes": render_scenes(packet_for(state)),
    }
    return json.dumps(body)


SPOT_WRITER_NODE = NodeSpec(
    name="spot_writer",
    schema_=SpotIdeas,
    patch=SpotIdeas,
    goal=lambda _state: SPOT_WRITER,
    task=_task,
    merge=replace,
)


def spot_writer(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    if state.script is None or state.edit_plan is None:
        return {"spots": []}
    try:
        ideas = run_node(SPOT_WRITER_NODE, state, runtime)
    except NodeRetriesExhausted:
        return {"spots": [], "flags": ["spot_generation_failed"], "stage": "edit"}
    assert isinstance(ideas, SpotIdeas)
    return {"spots": _spots(state, ideas)}
