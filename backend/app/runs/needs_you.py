"""Review cards and the one needs-you count model: pure, shared by the proposal view and the run list."""

import hashlib
from collections.abc import Mapping

from app.contracts.pipeline import CheckResult, Issue, Spot
from app.runs.checks import AGENT_ONLY_CHECKS, REVIEWER_CHECK, SOFT_CHECKS
from app.runs.schemas import NeedsYouSummary


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def reviewer_issue_id(issue: Issue) -> str:
    """A reviewer note's stable id: a hash of where, problem and fix, the same on every version."""
    key = f"{issue.where}\0{_norm(issue.problem)}\0{_norm(issue.fix)}"
    return "reviewer-" + hashlib.sha256(key.encode()).hexdigest()[:12]


def rekeyed(checks: list[CheckResult]) -> list[CheckResult]:
    """Reviewer issue ids as a hash of where, problem and fix, so one note keeps its id across versions."""
    return [
        check.model_copy(
            update={
                "issues": [
                    issue.model_copy(update={"issue_id": reviewer_issue_id(issue)}) for issue in check.issues
                ]
            }
        )
        if check.name == REVIEWER_CHECK
        else check
        for check in checks
    ]


def issues_of(checks: list[CheckResult]) -> list[Issue]:
    """Open issues for review cards: failed checks' issues plus advisory reviewer issues.

    Reviewer ids are re-keyed first, so every caller (proposal view, run list, counts) dedupes the
    same note the same way, whatever id an older row stored it under.

    One card per issue_id: the same reviewer issue can be saved in more than one check result
    across versions, so the first occurrence is kept, upgraded to structural when any copy of
    that id is structural. Order is otherwise preserved.
    """
    open_issues = [
        issue.model_copy(update={"blocking": False}) if check.name in SOFT_CHECKS else issue
        for check in rekeyed(checks)
        if check.name not in AGENT_ONLY_CHECKS and (not check.passed or check.name == REVIEWER_CHECK)
        for issue in check.issues
    ]
    structural = {issue.issue_id for issue in open_issues if issue.structural}
    cards: dict[str, Issue] = {}
    for issue in open_issues:
        if issue.issue_id in cards:
            continue
        cards[issue.issue_id] = (
            issue
            if issue.structural or issue.issue_id not in structural
            else issue.model_copy(update={"structural": True})
        )
    return list(cards.values())


def answered(spots: list[Spot], choices: Mapping[str, tuple[str, str]]) -> list[Spot]:
    """Spots with the latest valid choice (fix_id, by) applied; a choice of an unknown fix is ignored."""
    return [
        spot.model_copy(update={"chosen_fix_id": choice[0], "chosen_by": choice[1]})
        if (choice := choices.get(spot.spot_id)) is not None
        and choice[0] in {fix.fix_id for fix in spot.fixes}
        else spot
        for spot in spots
    ]


def needs_you_summary(issues: list[Issue], spots: list[Spot]) -> NeedsYouSummary:
    """Card units: ``issues`` from ``issues_of``, ``spots`` with choices applied (``answered``)."""
    blocking = sum(1 for issue in issues if issue.source == "check" and issue.blocking is not False)
    return NeedsYouSummary(
        blocking=blocking,
        questions=sum(1 for spot in spots if spot.chosen_fix_id is None),
        suggestions=sum(1 for issue in issues if issue.source != "user") - blocking,
    )
