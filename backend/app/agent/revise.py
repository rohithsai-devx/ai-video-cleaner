"""Revise a draft against its open issues while preserving unrelated items."""

import json
from collections.abc import Callable
from typing import Any

from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict

from app.agent.state import Ctx, make_call
from app.contracts.agent_loop import Attempt, Issue
from app.contracts.pipeline import (
    AgentState,
    BlockPatch,
    Drop,
    EditPlan,
    Script,
    Step,
    TranscriptContext,
)

RETRY_PATCH = (
    "These issues are still open. Fix each one using the scene evidence. Return only the items you "
    "change; everything else stays exactly as it is."
)
RETRY_FULL = (
    "These issues are still open. Fix each one using the scene evidence. Some need items regrouped or "
    "added, so return the full draft; keep everything the issues do not touch exactly as it is."
)


class NodeSpec(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    name: str
    schema_: type[BaseModel]  # full draft, first attempt (and structural retries)
    patch: type[BaseModel]  # changed items only, retries
    goal: Callable[[AgentState], str]  # system prompt; may depend on voice
    task: Callable[[AgentState], str]  # user message: render_scenes(...) + node inputs
    merge: Callable[[BaseModel, BaseModel], BaseModel]  # code applies the patch; others kept


def open_issues(log: list[Attempt]) -> list[Issue]:
    """Issues still open: the latest round's, plus user asks (no check can close those)."""
    if not log:
        return []
    out = {issue.issue_id or f"{issue.where}:{issue.problem}": issue for issue in log[-1].issues}
    for attempt in log[:-1]:
        for issue in attempt.issues:
            if issue.source == "user":
                out.setdefault(issue.issue_id or f"{issue.where}:{issue.problem}", issue)
    return list(out.values())


def render_retry(draft: dict[str, Any], issues: list[Issue], *, full: bool) -> str:
    body = {
        "current_draft": draft,
        "open_issues": [
            issue.model_dump(mode="json", include={"where", "span", "problem", "evidence", "fix"})
            for issue in issues
        ],
    }
    return f"{RETRY_FULL if full else RETRY_PATCH}\n\n{json.dumps(body)}"


def messages_for(spec: NodeSpec, state: AgentState) -> tuple[list[dict[str, str]], type[BaseModel], bool]:
    """The messages, the schema to ask for, and whether the answer is a patch to merge."""
    prefix = [
        {"role": "system", "content": spec.goal(state)},
        {"role": "user", "content": spec.task(state)},
    ]
    log = state.attempts_log.get(spec.name, [])
    if not log:
        return prefix, spec.schema_, False
    issues = open_issues(log)
    full = spec.patch is spec.schema_ or any(
        issue.structural or issue.where in ("", "draft", "plan") for issue in issues
    )
    retry = {"role": "user", "content": render_retry(log[-1].draft, issues, full=full)}
    return [*prefix, retry], (spec.schema_ if full else spec.patch), not full


def run_node(spec: NodeSpec, state: AgentState, runtime: Runtime[Ctx]) -> BaseModel:
    messages, schema, is_patch = messages_for(spec, state)
    call = make_call(runtime.context.workspace_id, state.run_id, spec.name)
    out = runtime.context.bundle.complete(call, messages, schema)
    if not is_patch:
        return out
    draft = spec.schema_.model_validate(state.attempts_log[spec.name][-1].draft)
    affected = {issue.where for issue in open_issues(state.attempts_log[spec.name])}
    if isinstance(draft, Script) and isinstance(out, ScriptPatch):
        out = out.model_copy(update={"blocks": [block for block in out.blocks if block.block_id in affected]})
    elif isinstance(draft, EditPlan) and isinstance(out, PlanPatch):
        allowed = {
            entry.seg_id for entry in draft.entries if entry.seg_id in affected or entry.block_id in affected
        }
        if state.script is not None:
            allowed.update(
                seg_id
                for block in state.script.blocks
                if block.block_id in affected
                for seg_id in block.seg_ids
            )
        out = out.model_copy(update={"entries": [entry for entry in out.entries if entry.seg_id in allowed]})
    return spec.merge(draft, out)


# ---------- patch shapes and merges ----------


class ScriptPatch(BaseModel):
    blocks: list[BlockPatch]


class EntryChange(BaseModel):
    seg_id: str
    action: str
    speed: float = 1.0
    block_id: str | None = None
    reasoning: str = ""


class PlanPatch(BaseModel):
    entries: list[EntryChange]


class TranscriptPatch(BaseModel):
    steps: list[Step] | None = None
    drops: list[Drop] | None = None
    key_terms: list[str] | None = None


def merge_script(draft: BaseModel, patch: BaseModel) -> BaseModel:
    assert isinstance(draft, Script) and isinstance(patch, ScriptPatch)
    changes = {block.block_id: block.text for block in patch.blocks}
    blocks = []
    for block in draft.blocks:
        text = changes.get(block.block_id)
        if text is None or text == block.text:
            blocks.append(block)
            continue
        old, new = len(block.text.split()), len(text.split())
        est = block.est_dur * new / old if old else block.est_dur
        blocks.append(block.model_copy(update={"text": text, "est_dur": round(est, 3)}))
    return draft.model_copy(update={"blocks": blocks})


def merge_plan(draft: BaseModel, patch: BaseModel) -> BaseModel:
    assert isinstance(draft, EditPlan) and isinstance(patch, PlanPatch)
    changes = {change.seg_id: change for change in patch.entries}
    entries = []
    for entry in draft.entries:
        change = changes.pop(entry.seg_id, None)
        if change is None or change.action not in ("keep", "cut", "speed"):
            entries.append(entry)
            continue
        update: dict[str, Any] = {"action": change.action, "speed": change.speed}
        if change.block_id is not None:
            update["block_id"] = change.block_id
        if change.reasoning:
            update["reasoning"] = change.reasoning
        entries.append(entry.model_copy(update=update))
    return draft.model_copy(update={"entries": entries})


def merge_transcript(draft: BaseModel, patch: BaseModel) -> BaseModel:
    assert isinstance(draft, TranscriptContext) and isinstance(patch, TranscriptPatch)
    update = {key: value for key, value in patch.model_dump().items() if value is not None}
    return draft.model_validate({**draft.model_dump(), **update})


def replace(_draft: BaseModel, patch: BaseModel) -> BaseModel:
    return patch
