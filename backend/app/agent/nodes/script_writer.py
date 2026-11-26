"""One structured call that writes the cleaned blocks from the scene packet.

AI voice is spoken here, so the script stage is judged on measured seconds, not a word estimate.

``line_writer`` (anchored AI narration) rewrites each block into lines once the edit plan is settled:
one line per moment it narrates, each spoken as its own clip and placed on its moment.
"""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from langgraph.runtime import Runtime
from pydantic import BaseModel

from app.agent.nodes.vlm_context import anchored
from app.agent.prompts import SCRIPT_WRITER_AI, SCRIPT_WRITER_NO_SPEECH, SCRIPT_WRITER_ORIGINAL, WRITE_LINES
from app.agent.revise import (
    NodeSpec,
    ScriptPatch,
    allowed_blocks,
    call_with_repair,
    merge_script,
    repair_feedback,
    run_node,
)
from app.agent.state import Ctx, make_call
from app.contracts.pipeline import AgentState, EDLEntry, Event, Line, Script, ScriptBlock
from app.providers.errors import InvalidResponse, ProviderError
from app.runs.anchoring import (
    BlockPlacement,
    kept_seconds,
    line_key,
    line_on_time,
    moment_budgets,
    offered_moments,
    place_block,
    quiet_notes,
    validate_lines,
    word_budget,
)
from app.runs.checks import (
    DEAD_AIR_S,
    REVIEWER_CHECK,
    SOFT_CHECKS,
    content_kept,
    edit_checks,
    estimate_script,
    matching_clips,
    segment_bounds,
)
from app.runs.packet import packet_for, render_scenes

log = logging.getLogger(__name__)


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


def _lines_kept(state: AgentState, script: Script) -> Script:
    """A block keeps its lines only while its text is the text they spell in the draft it revised;
    any lines the model returned are dropped (line_writer writes lines, after the edit plan)."""
    log = state.attempts_log.get("script_writer", [])
    previous = state.script
    if previous is None and log and "blocks" in log[-1].draft:
        previous = Script.model_validate(log[-1].draft)
    before = {} if previous is None else {b.block_id: b for b in previous.blocks}
    blocks = []
    for block in script.blocks:
        old = before.get(block.block_id)
        lines = old.lines if old is not None and old.lines and old.text == block.text else []
        blocks.append(block if block.lines == lines else block.model_copy(update={"lines": lines}))
    return script.model_copy(update={"blocks": blocks})


def script_writer(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    script = run_node(SCRIPT_WRITER, state, runtime)
    assert isinstance(script, Script)
    script = _lines_kept(state, script)
    out: dict[str, Any] = {"script": estimate_script(script, state.voice_wps)}
    speak = runtime.context.speak
    if state.voice == "ai" and speak is not None:
        out["clip_seconds"] = _spoken(state, script, speak)
    return out


# ---------- anchored AI narration: lines on moments ----------

SPEECH_S = 2.0  # the speaker's own words within this far of a moment go to the line writer


class WrittenLine(BaseModel):
    text: str
    event_t: float | None = None


class WrittenLines(BaseModel):
    lines: list[WrittenLine]


@dataclass(frozen=True)
class _Written:
    lines: list[Line]
    seconds: list[float]


def _runs(entries: Sequence[EDLEntry]) -> dict[str, int]:
    """How many separate runs of kept entries each block has (a block split by another has two)."""
    runs: dict[str, int] = {}
    previous: str | None = None
    for entry in sorted(entries, key=lambda e: e.src[0]):
        if entry.action == "cut":
            continue
        if entry.block_id is not None and entry.block_id != previous:
            runs[entry.block_id] = runs.get(entry.block_id, 0) + 1
        previous = entry.block_id
    return runs


def _speech(state: AgentState, t: float) -> str:
    return " ".join(w.w.strip() for w in state.pre.words if t - SPEECH_S <= w.start <= t + SPEECH_S)


def lines_task(
    state: AgentState, block: ScriptBlock, group: Sequence[EDLEntry], moments: Sequence[Event]
) -> str:
    """The line writer's input for one block: moments with word budgets, its text, key terms, speech."""
    times = [m.t for m in moments]
    budgets = moment_budgets(times, group, state.voice_wps)
    start = min(e.src[0] for e in group)
    intro = (
        word_budget(kept_seconds(group, start, times[0]), state.voice_wps) if times[0] > start + 1e-6 else 0
    )
    body = {
        "MOMENTS": [
            {"t": m.t, "what": m.what, "budget_words": b, "speech": _speech(state, m.t)}
            for m, b in zip(moments, budgets, strict=True)
        ],
        "TEXT": block.text,
        "KEY_TERMS": [] if state.transcript_ctx is None else state.transcript_ctx.key_terms,
        "INTRO_BUDGET_WORDS": intro,
    }
    return json.dumps(body, ensure_ascii=False)


def _placement(
    state: AgentState,
    block_id: str,
    lines: Sequence[Line],
    seconds: Sequence[float],
    group: Sequence[EDLEntry],
) -> BlockPlacement:
    assert state.edit_plan is not None
    return place_block(
        lines,
        seconds,
        block_id,
        group,
        state.seg_contexts,
        state.pre.fps,
        all_entries=state.edit_plan.entries,
        bounds=segment_bounds(state.pre.segments),
        drops=[] if state.transcript_ctx is None else state.transcript_ctx.drops,
    )


def _on_time(
    state: AgentState, block: ScriptBlock, group: Sequence[EDLEntry], speak: Callable[[str], float]
) -> _Written | None:
    """The block's current lines when they still place on this plan and start on time, else None."""
    seconds = [float(speak(line.text)) for line in block.lines]
    try:
        placed = _placement(state, block.block_id, block.lines, seconds, group)
    except ValueError:
        return None
    if line_on_time(placed, state.voice_wps, [len(line.text.split()) for line in block.lines]):
        return None
    return _Written(list(block.lines), seconds)


def _write(
    state: AgentState,
    runtime: Runtime[Ctx],
    block: ScriptBlock,
    group: Sequence[EDLEntry],
    moments: Sequence[Event],
    speak: Callable[[str], float],
) -> _Written | None:
    """Lines for one block, validated, spoken, placed and timing-checked; None after the attempt
    budget (the block keeps one clip). Repair notes name the exact problem ("line 3: 9 words, budget 5")."""
    times = [m.t for m in moments]
    messages = [
        {"role": "system", "content": WRITE_LINES},
        {"role": "user", "content": lines_task(state, block, group, moments)},
    ]
    call = make_call(runtime.context.workspace_id, state.run_id, "line_writer")

    def attempt(error: InvalidResponse | None) -> _Written:
        current = (
            messages
            if error is None
            else [*messages, {"role": "user", "content": repair_feedback(error, "WrittenLines")}]
        )
        out = runtime.context.bundle.complete(call, current, WrittenLines)
        content = out.model_dump_json()
        lines = [
            Line(
                text=" ".join(item.text.split()),
                event_t=None if item.event_t is None else round(item.event_t, 2),
            )
            for item in out.lines
        ]
        notes = validate_lines(lines, times, group, state.voice_wps) if lines else ["no lines"]
        if notes:
            raise InvalidResponse("\n".join(notes), content)
        seconds = [float(speak(line.text)) for line in lines]
        try:
            placed = _placement(state, block.block_id, lines, seconds, group)
        except ValueError as exc:
            raise InvalidResponse(str(exc), content) from exc
        timing = line_on_time(placed, state.voice_wps, [len(line.text.split()) for line in lines])
        # dead_air would reject a block whose lines leave long silences: tell the writer now
        timing += quiet_notes(placed, state.voice_wps, DEAD_AIR_S)
        if timing:
            raise InvalidResponse("\n".join(timing), content)
        return _Written(lines, seconds)

    try:
        return call_with_repair(call.stage, attempt, runtime.context.max_attempts)
    except ProviderError:
        log.info("line writer fell back to one clip for run %s block %s", state.run_id, block.block_id)
        return None


def _hard_failures(state: AgentState) -> set[tuple[str, str]]:
    results = edit_checks(state, packet_for(state))
    return {
        (check.name, issue.where)
        for check in results
        if not check.passed and check.name not in SOFT_CHECKS
        for issue in check.issues
    }


def line_writer(state: AgentState, runtime: Runtime[Ctx]) -> dict[str, Any]:
    """Anchored AI narration: rewrite each block over its named moments, one clip per line.

    Runs once the edit plan is settled (a line's room depends on the picture the plan keeps). A block
    keeps its lines when they still place and start on time; it gets new ones when it has none (or
    they no longer fit) and this run may reword it; otherwise it keeps one clip. A block whose lines
    would break a hard check that passed before keeps its earlier text. With anchored narration off,
    the original voice, or no line speaker, nothing changes.
    """
    speak = runtime.context.speak_line
    script, plan = state.script, state.edit_plan
    if not anchored(state) or speak is None or script is None or plan is None or state.transcript_ctx is None:
        return {}
    allowed = allowed_blocks(state, state.attempts_log.get("script_writer", []))
    by_ctx = {ctx.seg_id: ctx for ctx in state.seg_contexts}
    runs = _runs(plan.entries)
    clips = dict(state.clip_seconds)
    changed: dict[str, ScriptBlock] = {}
    for block in script.blocks:
        group = sorted(
            (e for e in plan.entries if e.block_id == block.block_id and e.action != "cut"),
            key=lambda e: e.src[0],
        )
        if not group or runs.get(block.block_id) != 1:
            continue
        may_write = allowed is None or block.block_id in allowed
        written: _Written | None = None
        if block.lines:
            written = _on_time(state, block, group, speak)
            if written is None and not may_write:
                changed[block.block_id] = block.model_copy(update={"lines": []})  # one clip, same text
                continue
        elif not may_write:
            continue
        if written is None:
            events = [
                event
                for seg_id in dict.fromkeys(e.seg_id for e in group)
                if (ctx := by_ctx.get(seg_id))
                for event in ctx.events
            ]
            moments = offered_moments(
                events,
                group,
                plan.entries,
                state.pre.segments,
                state.seg_contexts,
                state.transcript_ctx.drops,
            )
            written = _write(state, runtime, block, group, moments, speak) if moments else None
            if written is None:
                if block.lines:
                    changed[block.block_id] = block.model_copy(update={"lines": []})
                continue
            text = " ".join(line.text for line in written.lines)
            est = round(len(text.split()) / state.voice_wps, 3) if state.voice_wps > 0 else block.est_dur
            changed[block.block_id] = block.model_copy(
                update={"text": text, "lines": written.lines, "est_dur": est}
            )
        for k, seconds in enumerate(written.seconds):
            clips[line_key(block.block_id, k)] = seconds
    if not changed and clips == state.clip_seconds:
        return {}
    original = {b.block_id: b for b in script.blocks}
    for block_id, block in changed.items():
        if block.text != original[block_id].text:
            clips.pop(block_id, None)  # the block's own clip was spoken for its earlier text
    before = _hard_failures(state)
    for _ in range(2):  # a reverted block can only remove failures, so two passes settle it
        draft = script.model_copy(update={"blocks": [changed.get(b.block_id, b) for b in script.blocks]})
        broken = {
            where
            for name, where in _hard_failures(
                state.model_copy(update={"script": draft, "clip_seconds": clips})
            )
            if (name, where) not in before and where in changed
        }
        if not broken:
            break
        for block_id in broken:
            clips = {k: v for k, v in clips.items() if not k.startswith(f"{block_id}#")}
            if block_id in state.clip_seconds:  # back to its earlier text: its own clip again
                clips[block_id] = state.clip_seconds[block_id]
            before_block = original[block_id]
            if before_block.lines and changed[block_id] != before_block.model_copy(update={"lines": []}):
                # its old lines no longer fit (that is why it was rewritten): one clip, earlier text
                changed[block_id] = before_block.model_copy(update={"lines": []})
            else:
                del changed[block_id]
    new_script = script.model_copy(update={"blocks": [changed.get(b.block_id, b) for b in script.blocks]})
    shipped = state.model_copy(update={"script": new_script, "clip_seconds": clips})
    rewrites = [
        (
            original[block_id],
            block,
            [
                *state.transcript_ctx.key_terms,
                *(
                    t
                    for seg_id in block.seg_ids
                    if (ctx := by_ctx.get(seg_id))
                    for t in (*ctx.screen_text, *ctx.headings)
                ),
            ],
        )
        for block_id, block in changed.items()
        if block.lines and original[block_id].text != block.text
    ]
    advice = [check for check in state.checks if check.name == REVIEWER_CHECK]
    checks = [*edit_checks(shipped, packet_for(shipped)), *advice, content_kept(rewrites)]
    return {"script": new_script, "clip_seconds": clips, "checks": checks}
