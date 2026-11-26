"""One agent invocation: build the graph, run it off the event loop, publish progress.

The pipeline stage owns the transactions and the status moves; this module only computes a proposal.
Progress publishes as best-effort ``run.progress`` events from the graph's node updates, and a failure
there never interrupts proposal generation. The bundle is required: a configuration without one is the
caller's error, never a fallback to a stub proposal.
"""

import asyncio
import dataclasses
import logging
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any, Protocol
from uuid import UUID

from app.agent.agent import Draft, build_graph, checkpointer, initial_state, invoke, to_output
from app.agent.revise import WHOLE_DRAFT, block_of
from app.agent.state import Bundle
from app.contracts.enums import RunMode, VoiceMode
from app.contracts.events import RunProgressEvent
from app.contracts.pipeline import (
    AgentState,
    Attempt,
    EditPlan,
    FixOptions,
    Issue,
    PreprocessResult,
    Proposal,
    Script,
    SegContext,
    TranscriptContext,
)
from app.runs.chapters import chapters_from_steps
from app.shared import events

log = logging.getLogger(__name__)

_PROGRESS_NODES = {"vlm_context", "transcript_context", "video_editor"}


class _RunRef(Protocol):
    """The run shape the invocation reads. The concrete type is ``runs.lifecycle.RunRef``; the agent
    package never imports the lifecycle, because the agent does not write run status."""

    @property
    def id(self) -> UUID: ...

    @property
    def attempt(self) -> int: ...

    @property
    def workspace_id(self) -> UUID: ...

    @property
    def mode(self) -> RunMode: ...

    @property
    def intent(self) -> str | None: ...

    @property
    def summary(self) -> str | None: ...


async def run(
    run: _RunRef,
    pre: PreprocessResult,
    bundle: Bundle,
    *,
    voice: VoiceMode = "original",
    fix_options: FixOptions | None = None,
    reviewer: Bundle | None = None,
    speak: Callable[[str], float] | None = None,
    speak_line: Callable[[str], float] | None = None,
) -> Draft:
    """Invoke the graph for this attempt and return its draft, publishing progress along the way."""
    loop = asyncio.get_running_loop()
    pending: list[Future[None]] = []
    progress_state: dict[str, Any] = {}

    def on_update(node: str, update: dict[str, Any]) -> None:
        if node not in _PROGRESS_NODES:
            return
        try:
            progress_state.update(update)
            if node == "vlm_context":
                progress_state["has_seg_contexts"] = True
            elif node == "transcript_context":
                progress_state["has_transcript_ctx"] = True
            elif node == "video_editor":
                progress_state["has_edit_plan"] = True
            event = _progress(progress_state)
            pending.append(
                asyncio.run_coroutine_threadsafe(events.publish(run.id, "run.progress", event), loop)
            )
        except Exception:  # noqa: BLE001 - progress must not interrupt proposal generation
            log.warning("could not schedule progress for run %s", run.id, exc_info=True)

    try:
        return await asyncio.to_thread(
            _propose,
            run,
            pre,
            bundle,
            voice,
            fix_options or FixOptions(),
            on_update,
            reviewer,
            speak,
            speak_line,
        )
    finally:
        if pending:
            await asyncio.gather(*(asyncio.wrap_future(future) for future in pending), return_exceptions=True)


def _propose(
    run: _RunRef,
    pre: PreprocessResult,
    bundle: Bundle,
    voice: VoiceMode,
    fix_options: FixOptions,
    on_update: Callable[[str, dict[str, Any]], None] | None = None,
    reviewer: Bundle | None = None,
    speak: Callable[[str], float] | None = None,
    speak_line: Callable[[str], float] | None = None,
) -> Draft:
    raw = invoke(
        build_graph(checkpointer()),
        initial_state(run, pre, voice=voice, fix_options=fix_options),
        bundle,
        thread_id=f"{run.id}:{run.attempt}",
        workspace_id=str(run.workspace_id),
        on_update=on_update,
        reviewer=reviewer,
        speak=speak,
        speak_line=speak_line,
    )
    return to_output(raw)


def fix_node(proposal: Proposal, issues: list[Issue], voice: VoiceMode) -> str:
    """Which node a fix revises: script blocks -> script_writer, plan entries -> video_editor.

    With the original voice the script is exactly what is heard, so only regrouping (a structural
    issue on a block) goes to the writer; everything else acts on the cut.
    """
    blocks = {block.block_id for block in proposal.script.blocks}
    on_blocks = [issue for issue in issues if issue.where in blocks or issue.items]
    if voice == "original":
        return "script_writer" if any(issue.structural for issue in on_blocks) else "video_editor"
    if on_blocks or all(issue.source == "user" for issue in issues):
        return "script_writer"
    return "video_editor"


def fix_scope(proposal: Proposal, issues: list[Issue]) -> list[str] | None:
    """The blocks a card fix may reword: the blocks its chosen cards are on.

    None (the whole script) for a free-text request with no card, or when a card is about the whole
    draft. A grouped card counts each block it lists. A card on a plan entry with no block adds none.
    """
    cards = [issue for issue in issues if issue.source != "user"]
    if not cards:
        return None
    # Cards plus a whole-video instruction ("make it all more formal") stay a whole-video request.
    if any(issue.source == "user" and issue.where in WHOLE_DRAFT for issue in issues):
        return None
    scope: set[str] = set()
    for card in cards:
        if card.items:
            scope.update(item.where for item in card.items)
            continue
        if card.where in WHOLE_DRAFT:
            return None
        block = block_of(card, proposal.script, proposal.edit_plan)
        if block is not None:
            scope.add(block)
    known = [block.block_id for block in proposal.script.blocks]
    return [block_id for block_id in known if block_id in scope]


def widened(proposal: Proposal, script: Script, scope: list[str] | None) -> list[str]:
    """Blocks a scoped fix reworded outside its scope (a hard check failed there), in script order."""
    if scope is None:
        return []
    before = {block.block_id: block.text for block in proposal.script.blocks}
    return [
        block.block_id
        for block in script.blocks
        if block.block_id not in scope and before.get(block.block_id) != block.text
    ]


def fix_state(
    run: _RunRef,
    pre: PreprocessResult,
    proposal: Proposal,
    issues: list[Issue],
    *,
    voice: VoiceMode,
    fix_options: FixOptions,
) -> AgentState:
    """Seed a fresh graph from the stored proposal: the chosen node starts from its current draft with
    the chosen issues open, as if it had just been sent back."""
    node = fix_node(proposal, issues, voice)
    base = initial_state(run, pre, voice=voice, fix_options=fix_options).model_copy(
        update={
            "flags": [],
            "seg_contexts": list(proposal.seg_contexts),
            "transcript_ctx": proposal.transcript_ctx,
            "source": "user",
            "fix_scope": fix_scope(proposal, issues),
        }
    )
    draft = proposal.script if node == "script_writer" else proposal.edit_plan
    seed = Attempt(n=0, draft=draft.model_dump(mode="json"), issues=issues, score=-1.0)
    if node == "script_writer":
        # script None sends the orchestrator to the writer, which revises the seeded draft
        return base.model_copy(
            update={
                "stage": "script",
                "script": None,
                "edit_plan": proposal.edit_plan,
                "attempts_log": {node: [seed]},
            }
        )
    return base.model_copy(
        update={
            "stage": "edit",
            "script": proposal.script,
            "edit_plan": None,
            "attempts_log": {node: [seed]},
        }
    )


async def fix(
    run: _RunRef,
    pre: PreprocessResult,
    proposal: Proposal,
    issues: list[Issue],
    bundle: Bundle,
    *,
    voice: VoiceMode,
    fix_options: FixOptions,
    reviewer: Bundle | None = None,
    speak: Callable[[str], float] | None = None,
    speak_line: Callable[[str], float] | None = None,
) -> Draft:
    """Fix with AI: a new graph invocation (not a resume) from the chosen node to the end of the flow."""
    state = fix_state(run, pre, proposal, issues, voice=voice, fix_options=fix_options)

    def go() -> Draft:
        raw = invoke(
            build_graph(checkpointer()),
            state,
            bundle,
            thread_id=f"{run.id}:{run.attempt}:fix:v{proposal.version}",
            workspace_id=str(run.workspace_id),
            reviewer=reviewer,
            speak=speak,
            speak_line=speak_line,
        )
        draft = to_output(raw)
        return dataclasses.replace(draft, widened=widened(proposal, draft.script, state.fix_scope))

    return await asyncio.to_thread(go)


def _progress(state: dict[str, Any]) -> RunProgressEvent:
    seg_contexts: list[SegContext] | None = None
    if state.get("has_seg_contexts"):
        seg_contexts = [
            context if isinstance(context, SegContext) else SegContext.model_validate(context)
            for context in state.get("seg_contexts", [])
        ]

    edit_plan: EditPlan | None = None
    if state.get("has_edit_plan"):
        value = state.get("edit_plan")
        edit_plan = value if isinstance(value, EditPlan) else EditPlan.model_validate(value)

    transcript: TranscriptContext | None = None
    if state.get("has_transcript_ctx"):
        value = state.get("transcript_ctx")
        transcript = (
            value if isinstance(value, TranscriptContext) else TranscriptContext.model_validate(value)
        )

    pauses = None
    if seg_contexts is not None and edit_plan is not None:
        contexts = {context.seg_id: context for context in seg_contexts}
        pauses = sum(
            entry.action == "cut"
            and (context := contexts.get(entry.seg_id)) is not None
            and context.by == "code"
            for entry in edit_plan.entries
        )

    filler = None if transcript is None else sum(drop.kind == "filler" for drop in transcript.drops)
    retakes = (
        None
        if transcript is None
        else sum(drop.kind in ("false_start", "retake") for drop in transcript.drops)
    )
    slow_parts = None if edit_plan is None else sum(entry.action == "speed" for entry in edit_plan.entries)
    return RunProgressEvent(
        pauses=pauses,
        filler=filler,
        retakes=retakes,
        slow_parts=slow_parts,
        chapters=[] if transcript is None else chapters_from_steps(transcript.steps),
    )
