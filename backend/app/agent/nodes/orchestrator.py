"""Route drafts through checks, review, and bounded retries."""

import json
from typing import Any, Literal

from langgraph.graph import END
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import BaseModel

from app.agent.prompts import REVIEWER
from app.agent.revise import complete_with_repair
from app.agent.state import Ctx, make_call
from app.contracts.pipeline import (
    AgentState,
    Attempt,
    CheckResult,
    EditPlan,
    Issue,
    Script,
    TranscriptContext,
)
from app.runs import checks as code_checks
from app.runs.packet import Scene, packet_for, render_scenes

REVIEWER_CHECK = code_checks.REVIEWER_CHECK
_TASK = {
    "script_writer": "Judge this cleaned script.",
    "video_editor": "Judge this edit plan.",
}
_VERDICT = (
    "Return p_yes, the probability this draft is ready, and one issue per problem you find: where "
    "(the block_id or seg_id), problem (plain words a viewer understands, no ids), evidence (what the "
    "scenes show or say there) and fix (one concrete change). Return no issues when it is ready."
)


class ReviewerIssue(BaseModel):
    where: str
    problem: str
    evidence: str = ""
    fix: str = ""
    structural: bool = False


class Verdict(BaseModel):
    p_yes: float
    issues: list[ReviewerIssue] = []


def orchestrator(state: AgentState, runtime: Runtime[Ctx]) -> Command[Any]:
    if state.stage == "context":
        return Command(goto=["vlm_context", "transcript_context"], update={"stage": "script"})
    if state.stage == "done":
        return Command(goto=END)
    if state.stage == "script" and state.script is None:
        result = code_checks.fix_options_respected(state, state.source)
        if not result.passed:
            return _redo(state, "transcript_context", result.issues, [result], None, runtime)
        return Command(goto="script_writer")
    if state.stage == "edit" and state.edit_plan is None:
        return Command(goto="video_editor")
    return _review(state, runtime)


def _review(state: AgentState, runtime: Runtime[Ctx]) -> Command[Any]:
    if state.script is None or state.transcript_ctx is None:
        raise RuntimeError("review before the script exists")
    scenes = packet_for(state)
    results = _results(state, scenes)
    failed = [item for item in results if not item.passed]
    if failed:
        # Route to a responsible node that still has attempts: a capped writer must not swallow
        # the editor's own loop when the plan is what failed.
        alive = next(
            (
                item
                for item in failed
                if sum(a.n > 0 for a in state.attempts_log.get(_route_target(item), []))
                < runtime.context.max_attempts
            ),
            failed[0],
        )
        target = _route_target(alive)
        issues = [issue for item in failed if _route_target(item) == target for issue in item.issues]
        return _redo(state, target, issues, results, None, runtime)

    node: Literal["script_writer", "video_editor"] = (
        "script_writer" if state.stage == "script" else "video_editor"
    )
    verdict = judge(state, scenes, node, runtime)
    if verdict.p_yes >= runtime.context.accept_threshold:
        return _accept(state, node, results, verdict.p_yes, runtime)
    return _redo(state, node, reviewer_issues(state, verdict), results, verdict.p_yes, runtime)


def judge(state: AgentState, scenes: list[Scene], node: str, runtime: Runtime[Ctx]) -> Verdict:
    """The reviewer: a different model (Ctx.reviewer), judging the draft against the rendered scenes.

    The prompt never says who wrote the draft (models favour their own text).
    """
    reviewer = runtime.context.reviewer or runtime.context.bundle
    return complete_with_repair(
        reviewer,
        make_call(runtime.context.workspace_id, state.run_id, f"reviewer:{node}"),
        [
            {"role": "system", "content": f"{REVIEWER}\n\n{_VERDICT}"},
            {"role": "user", "content": f"{_TASK[node]}\n\n{_summary(state, scenes)}"},
        ],
        Verdict,
        runtime.context.max_attempts,
    )


def reviewer_issues(state: AgentState, verdict: Verdict) -> list[Issue]:
    spans: dict[str, tuple[float, float]] = {}
    if state.script is not None:
        spans.update({block.block_id: block.source_span for block in state.script.blocks})
    if state.edit_plan is not None:
        spans.update({entry.seg_id: entry.src for entry in state.edit_plan.entries})
    out: list[Issue] = []
    for n, item in enumerate(verdict.issues):
        span = spans.get(item.where, (0.0, state.pre.duration))
        out.append(
            Issue(
                issue_id=code_checks.issue_id("reviewer", REVIEWER_CHECK, item.where, n),
                where=item.where,
                span=span,
                problem=code_checks.plain_copy(item.problem, "The reviewer thinks this part can be better."),
                evidence=item.evidence,
                fix=item.fix,
                source="reviewer",
                structural=item.structural,
            )
        )
    if not out:  # a rejection with no itemised issue still needs something to act on
        out.append(
            Issue(
                issue_id=code_checks.issue_id("reviewer", REVIEWER_CHECK, "draft"),
                where="draft",
                span=(0.0, state.pre.duration),
                problem="The reviewer was not convinced this draft is ready.",
                source="reviewer",
            )
        )
    return out


def _results(state: AgentState, scenes: list[Scene]) -> list[CheckResult]:
    assert state.script is not None and state.transcript_ctx is not None
    references = code_checks.script_references(state.script, state.pre.segments, state.seg_contexts)
    if not references.passed:
        return [references]
    if state.stage == "edit":
        assert state.edit_plan is not None
        return code_checks.recheck(
            state.script,
            state.edit_plan,
            state.seg_contexts,
            state.transcript_ctx,
            state.pre.words,
            state.pre.segments,
            state.pre.duration,
            state.voice,
            state.voice_wps,
            state.fix_options,
            state.source,
            scenes=scenes,
            clip_seconds=state.clip_seconds or None,
        )
    # script_writer spoke the AI lines; keep only lengths whose text is still the text spoken.
    clips = code_checks.matching_clips(state.script, state.script, state.clip_seconds)
    return [
        code_checks.length_fit(
            state.script, state.voice_wps, voice=state.voice, scenes=scenes, clip_seconds=clips
        ),
        code_checks.one_scene_per_block(state.script, scenes, voice=state.voice),
        code_checks.no_repetition(state.script, state.voice),
        code_checks.key_terms_kept(
            state.script, state.transcript_ctx.key_terms, state.pre.words, scenes=scenes
        ),
        code_checks.coverage_order(state.script, state.pre.segments),
        code_checks.nothing_invented(state.script, state.pre.words, state.seg_contexts, scenes=scenes),
        code_checks.clean_only(state.script, state.pre.words, state.voice),
        code_checks.fix_options_respected(state, state.source),
        code_checks.reasons_plain(state),
    ]


def _route_target(result: CheckResult) -> str:
    if result.name == code_checks.FIX_OPTIONS_RESPECTED and result.target == "script_writer":
        return "transcript_context"
    return result.target


def score(results: list[CheckResult], p_yes: float | None) -> float:
    """Share of checks passed; the reviewer's p_yes only breaks ties."""
    passed = sum(item.passed for item in results) / len(results) if results else 1.0
    return round(passed + (0.0 if p_yes is None else p_yes / 100), 6)


def _draft(state: AgentState, node: str) -> BaseModel | None:
    if node == "script_writer":
        return state.script
    if node == "video_editor":
        return state.edit_plan
    if node == "transcript_context":
        return state.transcript_ctx
    return None


def _log_with(
    state: AgentState, node: str, issues: list[Issue], results: list[CheckResult], p_yes: float | None
) -> dict[str, list[Attempt]]:
    log = dict(state.attempts_log)
    draft = _draft(state, node)
    rounds = list(log.get(node, []))
    rounds.append(
        Attempt(
            n=max((attempt.n for attempt in rounds), default=0) + 1,
            draft={} if draft is None else draft.model_dump(mode="json"),
            issues=issues,
            score=score(results, p_yes),
        )
    )
    log[node] = rounds
    return log


def _accept(
    state: AgentState, node: str, results: list[CheckResult], p_yes: float, runtime: Runtime[Ctx]
) -> Command[Any]:
    log = _log_with(state, node, [], results, p_yes)
    if state.stage == "script":
        return _edit_after_script(state, {"checks": _with_advice(results, log), "attempts_log": log})
    return Command(
        goto="spot_writer",
        update={"stage": "done", "checks": _with_advice(results, log), "attempts_log": log},
    )


def _spoken_line_changed(script: Script | None, rounds: list[Attempt]) -> bool:
    """True when this script's lines differ from the draft those clip lengths were spoken for."""
    if script is None or len(rounds) < 2:
        return False
    previous = rounds[-2].draft
    blocks = previous.get("blocks") if isinstance(previous, dict) else None
    if not isinstance(blocks, list):
        return True
    old = {block.get("block_id"): block.get("text") for block in blocks if isinstance(block, dict)}
    return any(old.get(block.block_id) != block.text for block in script.blocks)


def best(log: list[Attempt]) -> Attempt:
    """Highest score; the earlier attempt wins a tie (quality across rounds is not monotonic)."""
    return max(log, key=lambda attempt: attempt.score)


def _edit_after_script(state: AgentState, update: dict[str, Any]) -> Command[Any]:
    update["stage"] = "edit"
    log = dict(update["attempts_log"])
    log["video_editor"] = []
    update["attempts_log"] = log
    if state.edit_plan is None or _spoken_line_changed(state.script, log.get("script_writer", [])):
        return Command(goto="video_editor", update=update)
    current = state.model_copy(update=update)
    assert current.script is not None
    blocks = {block.block_id: block for block in current.script.blocks}
    assignments = {entry.block_id for entry in state.edit_plan.entries}
    if any(
        entry.block_id is not None
        and (entry.block_id not in blocks or entry.seg_id not in blocks[entry.block_id].seg_ids)
        for entry in state.edit_plan.entries
    ) or any(block.text.strip() and block.block_id not in assignments for block in blocks.values()):
        update["edit_plan"] = None
        return Command(goto="video_editor", update=update)
    results = _results(current, packet_for(current))
    issues = [
        issue
        for check in results
        if not check.passed and _route_target(check) == "video_editor"
        for issue in check.issues
    ]
    if issues:
        log["video_editor"] = [
            Attempt(n=0, draft=state.edit_plan.model_dump(mode="json"), issues=issues, score=-1.0)
        ]
        return Command(goto="video_editor", update=update)
    return Command(goto="orchestrator", update=update)


def _with_advice(results: list[CheckResult], log: dict[str, list[Attempt]]) -> list[CheckResult]:
    checks = list(results)
    for node in ("script_writer", "video_editor"):
        attempts = log.get(node, [])
        if not attempts:
            continue
        issues = [issue for issue in best(attempts).issues if issue.source == "reviewer"]
        if issues:
            checks.append(
                CheckResult(
                    name=REVIEWER_CHECK,
                    passed=True,
                    target=node,
                    message="; ".join(issue.problem for issue in issues),
                    issues=issues,
                )
            )
    return checks


def _redo(
    state: AgentState,
    target: str,
    issues: list[Issue],
    results: list[CheckResult],
    p_yes: float | None,
    runtime: Runtime[Ctx],
) -> Command[Any]:
    log = _log_with(state, target, issues, results, p_yes)
    update: dict[str, Any] = {"attempts_log": log, "checks": _with_advice(results, log)}
    if sum(attempt.n > 0 for attempt in log[target]) < runtime.context.max_attempts:
        update["stage"] = "script" if target in ("script_writer", "transcript_context") else "edit"
        return Command(goto=target, update=update)

    # The cap: ship the best attempt, not the last, and keep its open issues for review.
    if "max_attempts" not in state.flags:
        update["flags"] = ["max_attempts"]
    chosen = best(log[target])
    shipped = _ship(state, target, chosen, update, runtime)
    if target == "transcript_context":
        chosen_ctx = update.get("transcript_ctx", state.transcript_ctx)
        if chosen_ctx is not None:
            allowed = set()
            if state.fix_options.filler:
                allowed.add("filler")
            if state.fix_options.retakes:
                allowed.update(("false_start", "retake"))
            update["transcript_ctx"] = chosen_ctx.model_copy(
                update={"drops": [drop for drop in chosen_ctx.drops if drop.kind in allowed]}
            )
        if state.stage == "edit":
            return Command(goto="spot_writer", update=update)
        if state.script is not None:
            update["stage"] = "edit"
            return Command(goto="video_editor", update=update)
        update["stage"] = "script"
        return Command(goto="script_writer", update=update)
    update["checks"] = _with_advice(_shipped_checks(state, shipped), update["attempts_log"])
    # END is only legal from the edit stage: a proposal leaving the graph must be complete, so a
    # capped script still gets its cut list from the editor, flagged for review.
    if target == "script_writer" and (
        state.stage == "script" or state.edit_plan is None or shipped.script != state.script
    ):
        return _edit_after_script(state, update)
    return Command(goto="spot_writer", update=update)


def _ship(
    state: AgentState, target: str, chosen: Attempt, update: dict[str, Any], runtime: Runtime[Ctx]
) -> AgentState:
    """Put the chosen attempt's draft in the update; returns the state as it will ship."""
    if not chosen.draft:
        return state
    field, model = {
        "script_writer": ("script", Script),
        "video_editor": ("edit_plan", EditPlan),
        "transcript_context": ("transcript_ctx", TranscriptContext),
    }[target]
    value = model.model_validate(chosen.draft)
    update[field] = value
    shipped: dict[str, Any] = {field: value}
    if target == "script_writer":
        log = dict(update["attempts_log"])
        log["video_editor"] = []  # the shipped plan must belong to the shipped script
        update["attempts_log"] = log
        speak = runtime.context.speak
        if state.voice == "ai" and speak is not None and isinstance(value, Script):
            # The clip store is the source of truth for a line's length: an earlier attempt's lines
            # were spoken when it was written, so speak returns their stored lengths, no new TTS.
            clips = {block.block_id: float(speak(block.text)) for block in value.blocks}
            update["clip_seconds"] = shipped["clip_seconds"] = clips
        elif state.script is not None and isinstance(value, Script):
            # No speaker: the clips were spoken for the last draft; keep only lines it shares.
            clips = code_checks.matching_clips(state.script, value, state.clip_seconds) or {}
            update["clip_seconds"] = shipped["clip_seconds"] = clips
    return state.model_copy(update=shipped)


def _shipped_checks(state: AgentState, shipped: AgentState) -> list[CheckResult]:
    return _results(shipped, packet_for(shipped)) if shipped.script is not None else list(state.checks)


def _summary(state: AgentState, scenes: list[Scene]) -> str:
    """The draft under review plus the scenes it is judged against."""
    draft: dict[str, Any] = {
        "allowed_fixes": state.fix_options.model_dump(mode="json"),
        "voice": state.voice,
        "scenes": render_scenes(scenes),
        "segments": [
            ctx.model_dump(mode="json", include={"seg_id", "label", "cuttable"}) for ctx in state.seg_contexts
        ],
        "script": None if state.script is None else state.script.model_dump(mode="json"),
    }
    if state.stage == "edit" and state.edit_plan is not None:
        draft["edit_plan"] = state.edit_plan.model_dump(mode="json")
        if state.voice == "ai" and state.script is not None:
            # what will actually play: each line over its fitted picture, and the frame it holds
            draft["plays"] = code_checks.plays(
                state.script,
                state.edit_plan,
                state.seg_contexts,
                scenes,
                state.clip_seconds or None,
                segments=state.pre.segments,
                drops=[] if state.transcript_ctx is None else state.transcript_ctx.drops,
            )
    return json.dumps(draft)
