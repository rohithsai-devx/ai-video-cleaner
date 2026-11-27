"""Route drafts through checks, review, and bounded retries."""

import json
from typing import Any, Literal

from langgraph.graph import END
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import BaseModel

from app.agent.prompts import REVIEWER
from app.agent.revise import allowed_blocks, block_of, complete_with_repair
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
# A settled draft goes to the line writer (anchored AI narration; a no-op otherwise), then spot_writer.
FINISH = "line_writer"
_TURN_NODES = ("script_writer", "video_editor")
EDITOR_TURNS = 2  # turns the writer must leave for the editor
STUCK_GAIN = 0.1  # a reviewed turn that raises the best p_yes by no more than this made no progress
STUCK_FLOOR = 0.3  # below this best p_yes, being stuck is not good enough to ship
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
    failed = [item for item in results if not item.passed and item.name not in code_checks.SOFT_CHECKS]
    if failed:
        targets = [_route_target(item) for item in failed]
        target = targets[0]
        if (
            target == "script_writer"
            and state.stage == "edit"
            and "video_editor" in targets
            and not _has_turn(state.attempts_log, "script_writer", runtime.context, logging=True)
        ):
            target = "video_editor"  # the writer's turns are spent; the editor keeps its reserve
        issues = [issue for item in failed if _route_target(item) == target for issue in item.issues]
        return _redo(state, target, issues, results, None, runtime)

    node: Literal["script_writer", "video_editor"] = (
        "script_writer" if state.stage == "script" else "video_editor"
    )
    verdict = judge(state, scenes, node, runtime)
    if verdict.p_yes >= runtime.context.accept_threshold:
        return _accept(state, node, results, verdict.p_yes, runtime)
    issues = reviewer_issues(state, verdict)
    if node == "script_writer":
        issues = _in_fix_scope(state, issues)
        if not issues:  # a scoped fix: the reviewer only wants other blocks, which it may not reword
            return _accept(state, node, results, verdict.p_yes, runtime)
    log = _log_with(state, node, issues, results, verdict.p_yes)
    chosen = _stuck(log[node])
    if chosen is not None:
        return _ship_stuck(state, node, log, chosen, runtime)
    return _redo(state, node, issues, results, verdict.p_yes, runtime)


def _in_fix_scope(state: AgentState, issues: list[Issue]) -> list[Issue]:
    """A scoped fix keeps only the reviewer's points on blocks it may change (or on no one block)."""
    allowed = allowed_blocks(state, state.attempts_log.get("script_writer", []))
    if allowed is None or state.script is None:
        return issues
    script = state.script
    return [
        issue
        for issue in issues
        if (block := block_of(issue, script, state.edit_plan)) is None or block in allowed
    ]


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
        return code_checks.edit_checks(state, scenes)
    return code_checks.script_checks(state, scenes)


def _route_target(result: CheckResult) -> str:
    if result.name == code_checks.FIX_OPTIONS_RESPECTED and result.target == "script_writer":
        return "transcript_context"
    return result.target


def score(results: list[CheckResult]) -> float:
    """Share of hard checks passed, less 0.001 per failed soft check (p_yes is kept on the Attempt)."""
    hard = [item for item in results if item.name not in code_checks.SOFT_CHECKS]
    soft_failed = sum(not item.passed for item in results if item.name in code_checks.SOFT_CHECKS)
    passed = sum(item.passed for item in hard) / len(hard) if hard else 1.0
    return round(passed - soft_failed / 1000, 6)


def _turns(log: dict[str, list[Attempt]]) -> int:
    """Writer and editor turns so far: attempts carry a run-wide turn number (a seed is n=0)."""
    return max((attempt.n for node in _TURN_NODES for attempt in log.get(node, [])), default=0)


def _has_turn(log: dict[str, list[Attempt]], target: str, ctx: Ctx, *, logging: bool = False) -> bool:
    """Whether target may take another turn; logging=True counts the draft about to be logged."""
    if target not in _TURN_NODES:
        return sum(attempt.n > 0 for attempt in log.get(target, [])) < ctx.max_attempts
    used = _turns(log) + (1 if logging else 0)
    reserve = EDITOR_TURNS if target == "script_writer" else 0
    return used + reserve < ctx.max_turns


def _stuck(rounds: list[Attempt]) -> Attempt | None:
    """The best reviewed turn when the last two reviewed turns made no progress, else None.

    Best is the highest p_yes, except that a draft some later check scored lower than at its review
    (the same draft, failing once a plan exists) ranks below every draft not known to fail.
    """
    streak: list[Attempt] = []
    for attempt in reversed(rounds):
        if attempt.n <= 0 or attempt.p_yes is None:
            break
        streak.insert(0, attempt)
    if len(streak) < 3:
        return None
    p = [attempt.p_yes or 0.0 for attempt in streak]
    if any(p[i] - max(p[:i]) > STUCK_GAIN for i in (len(p) - 2, len(p) - 1)):
        return None
    if max(p) < STUCK_FLOOR:
        return None
    worst = worst_scores(rounds)
    return max(streak, key=lambda attempt: (worst[id(attempt)] >= attempt.score - 1e-9, attempt.p_yes or 0.0))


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
    last = _turns(log) if node in _TURN_NODES else max((attempt.n for attempt in rounds), default=0)
    rounds.append(
        Attempt(
            n=last + 1,
            draft={} if draft is None else draft.model_dump(mode="json"),
            issues=issues,
            score=score(results),
            p_yes=p_yes,
        )
    )
    log[node] = rounds
    return log


def _accept(
    state: AgentState, node: str, results: list[CheckResult], p_yes: float, runtime: Runtime[Ctx]
) -> Command[Any]:
    log = _log_with(state, node, [], results, p_yes)
    if state.stage == "script":
        return _edit_after_script(state, {"checks": _with_advice(results, log, state), "attempts_log": log})
    return Command(
        goto=FINISH,
        update={"stage": "done", "checks": _with_advice(results, log, state), "attempts_log": log},
    )


def _ship_stuck(
    state: AgentState, node: str, log: dict[str, list[Attempt]], chosen: Attempt, runtime: Runtime[Ctx]
) -> Command[Any]:
    """Accept when stuck: ship the highest-p_yes turn, its reviewer points as advice, no review flag."""
    update: dict[str, Any] = {"attempts_log": log}
    shipped = _ship(state, node, chosen, update, runtime)
    update["checks"] = _with_advice(
        _shipped_checks(state, shipped), update["attempts_log"], shipped, {node: chosen}
    )
    if node == "script_writer":
        return _edit_after_script(state, update)  # a stuck script stage moves on to the editor
    update["stage"] = "done"
    return Command(goto=FINISH, update=update)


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
    """Most hard checks passed, then fewest soft findings (both in score), then p_yes.

    A draft is ranked by its worst known score: the same draft logged at the script stage and again
    once a plan exists failed whatever the later checks found, so it never outranks a draft that
    was only ever seen passing. The earlier attempt wins a tie (quality across rounds is not
    monotonic).
    """
    worst = worst_scores(log)
    return max(
        log,
        key=lambda attempt: (worst[id(attempt)], -1.0 if attempt.p_yes is None else attempt.p_yes),
    )


def worst_scores(log: list[Attempt]) -> dict[int, float]:
    """Each attempt's worst known score (by ``id``) across the attempts with the same draft.

    A seed's -1.0 means "not scored", not a failure: it neither lowers the draft's score nor is
    raised by it. An empty draft is no draft and never groups with another.
    """
    known: dict[str, float] = {}
    for attempt in log:
        if attempt.draft and attempt.score >= 0:
            key = _draft_key(attempt.draft)
            known[key] = min(known.get(key, attempt.score), attempt.score)
    return {
        id(attempt): known.get(_draft_key(attempt.draft), attempt.score)
        if attempt.draft and attempt.score >= 0
        else attempt.score
        for attempt in log
    }


def _draft_key(draft: dict[str, Any]) -> str:
    return json.dumps(draft, sort_keys=True)


def _edit_after_script(state: AgentState, update: dict[str, Any]) -> Command[Any]:
    update["stage"] = "edit"
    log = dict(update["attempts_log"])
    log["video_editor"] = []
    update["attempts_log"] = log
    current = state.model_copy(update=update)
    assert current.script is not None
    if (
        state.edit_plan is None
        or current.script != state.script  # an earlier draft ships: the plan was made for another
        or _spoken_line_changed(state.script, log.get("script_writer", []))
    ):
        return Command(goto="video_editor", update=update)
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


def _with_advice(
    results: list[CheckResult],
    log: dict[str, list[Attempt]],
    shipped: AgentState,
    chosen: dict[str, Attempt] | None = None,
) -> list[CheckResult]:
    """Reviewer points on the drafts that ship travel as advice: the chosen turn's when one was
    picked (accept when stuck), else the latest attempt with the shipped draft, else the best."""
    checks = list(results)
    drafts = {"script_writer": shipped.script, "video_editor": shipped.edit_plan}
    for node in _TURN_NODES:
        attempts = log.get(node, [])
        if not attempts:
            continue
        draft = drafts[node]
        current = None if draft is None else draft.model_dump(mode="json")
        source = (chosen or {}).get(node) or next(
            (a for a in reversed(attempts) if a.n > 0 and a.draft == current), best(attempts)
        )
        issues = [issue for issue in source.issues if issue.source == "reviewer"]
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
    if target == "script_writer" and state.fix_scope is None:
        issues = [*issues, *_key_terms_along(results, issues)]
    log = _log_with(state, target, issues, results, p_yes)
    update: dict[str, Any] = {"attempts_log": log, "checks": _with_advice(results, log, state)}
    if _has_turn(log, target, runtime.context):
        update["stage"] = "script" if target in ("script_writer", "transcript_context") else "edit"
        return Command(goto=target, update=update)

    # The budget is spent: ship the best attempt, not the last, and keep its open issues for review.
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
            return Command(goto=FINISH, update=update)
        if state.script is not None:
            update["stage"] = "edit"
            return Command(goto="video_editor", update=update)
        update["stage"] = "script"
        return Command(goto="script_writer", update=update)
    update["checks"] = _with_advice(_shipped_checks(state, shipped), update["attempts_log"], shipped)
    # END is only legal from the edit stage: a proposal leaving the graph must be complete, so a
    # capped script still gets its cut list from the editor, flagged for review.
    if target == "script_writer" and (
        state.stage == "script" or state.edit_plan is None or shipped.script != state.script
    ):
        return _edit_after_script(state, update)
    return Command(goto=FINISH, update=update)


def _key_terms_along(results: list[CheckResult], issues: list[Issue]) -> list[Issue]:
    """Missing key terms (soft, never a redo on their own) ride along on a writer redo something
    else triggered, capped so they do not crowd out the feedback that triggered it."""
    if any(issue.check == code_checks.KEY_TERMS_KEPT for issue in issues):
        return []
    return [
        code_checks.key_terms_for_writer(issue)
        for result in results
        if result.name == code_checks.KEY_TERMS_KEPT and not result.passed
        for issue in result.issues
    ]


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
