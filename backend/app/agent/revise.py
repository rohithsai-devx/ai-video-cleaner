"""Revise a draft against its open issues while preserving unrelated items."""

import json
from collections.abc import Callable
from functools import partial
from typing import Any

from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.state import Bundle, Ctx, make_call
from app.contracts.pipeline import (
    AgentState,
    Attempt,
    BlockPatch,
    Drop,
    EditPlan,
    Issue,
    Script,
    Span,
    Step,
    TranscriptContext,
)
from app.providers.bundle import Call
from app.providers.errors import InvalidResponse, NodeRetriesExhausted, ProviderError, TransportError
from app.providers.retry import retry_transport
from app.runs.checks import SOFT_CHECKS, matching_clips, plays
from app.runs.packet import packet_for

RETRY_PATCH = (
    "These issues are still open. Fix each one using the scene evidence. Return only the items you "
    "change; everything else stays exactly as it is."
)
HISTORY_TRIES = 3  # tries per focus block in the guided context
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


def render_retry(
    draft: dict[str, Any],
    issues: list[Issue],
    *,
    full: bool,
    history: dict[str, list[dict[str, Any]]] | None = None,
) -> str:
    """The retry message. history holds each focus block's last tries; issues are the open ones no
    focus block owns."""
    if "entries" in draft:
        draft = {
            **draft,
            "entries": [{**entry, "entry_index": i} for i, entry in enumerate(draft["entries"])],
        }
    focus = history or {}
    body: dict[str, Any] = {"current_draft": draft}
    if focus:
        body["block_history"] = focus
    body["open_issues"] = [
        issue.model_dump(
            mode="json",
            include={"where", "span", "problem", "evidence", "fix", *(("items",) if issue.items else ())},
        )
        for issue in issues
    ]
    return f"{RETRY_FULL if full else RETRY_PATCH}\n\n{json.dumps(body)}"


def _as[T: BaseModel](model: type[T], draft: dict[str, Any], key: str) -> T | None:
    if key not in draft:
        return None
    try:
        return model.model_validate(draft)
    except ValidationError:
        return None


def _block_of(issue: Issue, script: Script, plan: EditPlan | None) -> str | None:
    """The block an issue is about: named directly, by one of its scenes, or by a plan entry."""
    for block in script.blocks:
        if issue.where == block.block_id or issue.where in block.seg_ids:
            return block.block_id
    for entry in [] if plan is None else plan.entries:
        if issue.where == entry.seg_id and entry.block_id is not None:
            return entry.block_id
    return None


# Issue wheres that are about the whole draft, not one block.
WHOLE_DRAFT = frozenset({"", "draft", "video", "plan", "script"})


def block_of(issue: Issue, script: Script, plan: EditPlan | None) -> str | None:
    """The block an issue is about, or None when it names no block."""
    return _block_of(issue, script, plan)


def _hard(issue: Issue) -> bool:
    """A failing hard check's issue: the only reason a scoped fix may touch another block."""
    return issue.source == "check" and issue.check not in SOFT_CHECKS and issue.blocking is not False


def allowed_blocks(state: AgentState, log: list[Attempt]) -> set[str] | None:
    """The blocks a scoped fix may change: its scope plus every block a hard check failed on during
    the fix. None when the fix is not scoped (the whole script may change)."""
    if state.fix_scope is None:
        return None
    allowed = set(state.fix_scope)
    script = state.script or next(
        (draft for attempt in reversed(log) if (draft := _as(Script, attempt.draft, "blocks"))), None
    )
    if script is None:
        return allowed
    for attempt in log:
        for issue in attempt.issues:
            if _hard(issue) and (block := _block_of(issue, script, state.edit_plan)) is not None:
                allowed.add(block)
    return allowed


def keep_out_of_scope(draft: Script, out: Script, allowed: set[str]) -> Script:
    """Blocks outside ``allowed`` stay exactly as they were in ``draft``, whatever the writer returned.

    A block a structural redraft regrouped (its scenes changed) is left as returned: restoring it
    would make two blocks claim one scene.
    """
    before = {block.block_id: block for block in draft.blocks}
    return out.model_copy(
        update={
            "blocks": [
                before[block.block_id]
                if block.block_id in before
                and block.block_id not in allowed
                and before[block.block_id].seg_ids == block.seg_ids
                else block
                for block in out.blocks
            ]
        }
    )


def block_history(
    state: AgentState, log: list[Attempt], issues: list[Issue]
) -> tuple[dict[str, list[dict[str, Any]]], list[Issue]]:
    """Guided context: for each block an open issue names, its last tries with what was measured,
    plus the open issues no block owns.

    A try is {text, measured_s, picture_s, hold_s, issues}; the newest one also carries every open
    issue on the block, so a user's ask survives after its own try falls out of the window.
    """
    latest = log[-1].draft if log else {}
    script = _as(Script, latest, "blocks") or state.script
    if script is None:
        return {}, issues
    plan = _as(EditPlan, latest, "entries") or state.edit_plan
    owner = {id(i): _block_of(i, script, plan) for i in issues}
    focus = [b.block_id for b in script.blocks if b.block_id in owner.values()]
    rest = [i for i in issues if owner[id(i)] is None]
    if not focus:
        return {}, rest
    scenes = packet_for(state) if state.voice == "ai" else None
    history: dict[str, list[dict[str, Any]]] = {block_id: [] for block_id in focus}
    for attempt in [a for a in log if a.draft][-HISTORY_TRIES:]:
        tried = _as(Script, attempt.draft, "blocks") or script
        tried_plan = _as(EditPlan, attempt.draft, "entries") or plan
        clips = (matching_clips(state.script, tried, state.clip_seconds) if state.script else None) or {}
        rows: dict[str, dict[str, object]] = {}
        texts = {block.block_id: block for block in tried.blocks}
        if (
            scenes is not None
            and tried_plan is not None
            and all(entry.block_id is None or entry.block_id in texts for entry in tried_plan.entries)
        ):
            rows = {
                str(row["block_id"]): row
                for row in plays(
                    tried,
                    tried_plan,
                    state.seg_contexts,
                    scenes,
                    clips or None,
                    segments=state.pre.segments,
                    drops=[] if state.transcript_ctx is None else state.transcript_ctx.drops,
                )
            }
        for block_id in focus:
            block = texts.get(block_id)
            row = rows.get(block_id, {})
            on_block = [i for i in attempt.issues if _block_of(i, script, plan) == block_id]
            history[block_id].append(
                {
                    "text": "" if block is None else block.text,
                    "measured_s": clips.get(block_id),
                    "picture_s": row.get("picture_s"),
                    "hold_s": row.get("hold_s"),
                    "issues": on_block,
                }
            )
    for block_id, tries in history.items():
        newest = tries[-1]
        seen = {i.issue_id or f"{i.where}:{i.problem}" for i in newest["issues"]}
        newest["issues"] += [
            i
            for i in issues
            if owner[id(i)] == block_id and (i.issue_id or f"{i.where}:{i.problem}") not in seen
        ]
        for item in tries:
            item["issues"] = [
                i.model_dump(
                    mode="json",
                    include={"where", "span", "problem", "evidence", "fix", *(("items",) if i.items else ())},
                )
                for i in item["issues"]
            ]
    return history, rest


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
    history, rest = block_history(state, log, issues)
    retry = {"role": "user", "content": render_retry(log[-1].draft, rest, full=full, history=history)}
    return [*prefix, retry], (spec.schema_ if full else spec.patch), not full


def run_node(spec: NodeSpec, state: AgentState, runtime: Runtime[Ctx]) -> BaseModel:
    messages, schema, is_patch = messages_for(spec, state)
    call = make_call(runtime.context.workspace_id, state.run_id, spec.name)

    def complete(error: InvalidResponse | None) -> BaseModel:
        current = (
            messages
            if error is None
            else [*messages, {"role": "user", "content": repair_feedback(error, schema.__name__)}]
        )
        out = runtime.context.bundle.complete(call, current, schema)
        return _merge_response(spec, state, out, is_patch)

    return call_with_repair(call.stage, complete, runtime.context.max_attempts)


def _merge_response(spec: NodeSpec, state: AgentState, out: BaseModel, is_patch: bool) -> BaseModel:
    merged = _merged(spec, state, out, is_patch)
    log = state.attempts_log.get(spec.name, [])
    allowed = allowed_blocks(state, log) if log else None
    if allowed is not None and isinstance(merged, Script):
        # A scoped fix: the writer may reword only the blocks it was asked about (and any a hard
        # check failed on). The draft it revised is the reference for everything else.
        draft = _as(Script, log[-1].draft, "blocks")
        if draft is not None:
            merged = keep_out_of_scope(draft, merged, allowed)
    return merged


def _merged(spec: NodeSpec, state: AgentState, out: BaseModel, is_patch: bool) -> BaseModel:
    if not is_patch:
        return out
    draft = spec.schema_.model_validate(state.attempts_log[spec.name][-1].draft)
    issues = open_issues(state.attempts_log[spec.name])
    # A grouped issue (one card for several blocks) affects each block it lists.
    affected = {issue.where for issue in issues} | {item.where for issue in issues for item in issue.items}
    if isinstance(draft, Script) and isinstance(out, ScriptPatch):
        # A reviewer issue names the block or one of its scenes (where is a seg_id).
        block_ids = {
            block.block_id
            for block in draft.blocks
            if block.block_id in affected or any(seg_id in affected for seg_id in block.seg_ids)
        }
        out = out.model_copy(
            update={"blocks": [block for block in out.blocks if block.block_id in block_ids]}
        )
    elif isinstance(draft, EditPlan) and isinstance(out, PlanPatch):
        mapped = {
            seg_id
            for block in ([] if state.script is None else state.script.blocks)
            if block.block_id in affected
            for seg_id in block.seg_ids
        }
        changes = _plan_changes(draft, out)
        out = out.model_copy(
            update={
                "entries": [
                    change
                    for i, change in changes.items()
                    if draft.entries[i].seg_id in affected
                    or draft.entries[i].block_id in affected
                    or (draft.entries[i].block_id is None and draft.entries[i].seg_id in mapped)
                ]
            }
        )
    return spec.merge(draft, out)


def complete_with_repair[T: BaseModel](
    bundle: Bundle, call: Call, messages: list[dict[str, str]], schema: type[T], max_attempts: int
) -> T:
    def complete(error: InvalidResponse | None) -> T:
        current = (
            messages
            if error is None
            else [*messages, {"role": "user", "content": repair_feedback(error, schema.__name__)}]
        )
        return bundle.complete(call, current, schema)

    return call_with_repair(call.stage, complete, max_attempts)


def repair_feedback(error: InvalidResponse, schema: str) -> str:
    return (
        f"Your previous response could not be read as {schema}.\n"
        f"Previous response:\n{error.content}\nValidation errors:\n{error.feedback}\n"
        "Return a corrected response matching the requested schema."
    )


def call_with_repair[T](node: str, operation: Callable[[InvalidResponse | None], T], max_attempts: int) -> T:
    """Up to ``max_attempts`` calls; an ``InvalidResponse`` goes back to the model at once as repair
    feedback. Transport errors are waited out with backoff inside each attempt (``retry_transport``);
    one that outlasts that budget ends the node, since another attempt would only wait again."""
    repair = None
    for attempt in range(max_attempts):
        try:
            return retry_transport(partial(operation, repair), what=node)
        except ProviderError as exc:
            if not exc.retryable:
                raise
            if isinstance(exc, TransportError) or attempt == max_attempts - 1:
                raise NodeRetriesExhausted(node, attempt + 1, exc) from exc
            if isinstance(exc, InvalidResponse):
                repair = exc
    raise ValueError("max_attempts must be positive")


# ---------- patch shapes and merges ----------


class ScriptPatch(BaseModel):
    blocks: list[BlockPatch]


class EntryChange(BaseModel):
    seg_id: str
    entry_index: int | None = Field(
        default=None,
        ge=0,
        description="The exact entry_index in current_draft, required when a scene has multiple entries.",
    )
    src: Span | None = None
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
    before = {block.block_id: block.text for block in draft.blocks}
    blanked = [
        block_id
        for block_id, text in changes.items()
        if not text.strip() and before.get(block_id, "").strip()
    ]
    if blanked:
        # An emptied block has nothing to voice (premiere-720 died on TTS 400 empty_string); the
        # repair loop hands this back to the writer instead.
        raise InvalidResponse(
            f"Blocks {', '.join(blanked)} were given empty text. Every block you change needs "
            "narration; to say less, shorten the text instead of emptying it.",
            patch.model_dump_json(),
        )
    blocks = []
    for block in draft.blocks:
        text = changes.get(block.block_id)
        if text is None or text == block.text:
            blocks.append(block)
            continue
        old, new = len(block.text.split()), len(text.split())
        est = block.est_dur * new / old if old else block.est_dur
        # A rewritten block loses its lines: line_writer writes new ones for the new text.
        blocks.append(block.model_copy(update={"text": text, "est_dur": round(est, 3), "lines": []}))
    return draft.model_copy(update={"blocks": blocks})


def _plan_changes(draft: EditPlan, patch: PlanPatch) -> dict[int, EntryChange]:
    changes: dict[int, EntryChange] = {}
    for change in patch.entries:
        matches = [i for i, entry in enumerate(draft.entries) if entry.seg_id == change.seg_id]
        index = change.entry_index
        if index is None and len(matches) == 1:
            index = matches[0]
        if index not in matches or index in changes:
            raise InvalidResponse(
                "Each change must identify one existing entry_index from current_draft with its matching "
                "seg_id. Split scenes have multiple entries; use the exact entry_index. "
                "Do not target an entry twice.",
                patch.model_dump_json(),
            )
        assert index is not None
        changes[index] = change
    return changes


def merge_plan(draft: BaseModel, patch: BaseModel) -> BaseModel:
    assert isinstance(draft, EditPlan) and isinstance(patch, PlanPatch)
    changes = _plan_changes(draft, patch)
    entries = []
    for i, entry in enumerate(draft.entries):
        change = changes.get(i)
        if change is None or change.action not in ("keep", "cut", "speed"):
            entries.append(entry)
            continue
        update: dict[str, Any] = {"action": change.action, "speed": change.speed}
        if change.src is not None:
            update["src"] = change.src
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
