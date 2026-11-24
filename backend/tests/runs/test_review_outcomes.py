"""Review truth across a fix: carried spots, stable reviewer ids, free-text fixes, changes, needs-you."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.contracts.pipeline import (
    BlockPatch,
    CheckResult,
    Fix,
    FixOptions,
    FixPatch,
    Issue,
    Proposal,
    Spot,
    TranscriptContext,
)
from app.runs import lifecycle, review
from app.runs.changes import changes
from app.runs.checks import REVIEWER_CHECK
from app.runs.needs_you import answered, issues_of, needs_you_summary
from tests.agent.test_graph import REF, clip, fresh_segment, good_plan, good_script

_FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "proposal.json"


def _spot(spot_id: str, block_id: str) -> Spot:
    return Spot(
        spot_id=spot_id,
        span=(0.0, 1.0),
        question=f"Reword {block_id}?",
        fixes=[
            Fix(
                fix_id=f"fix_{block_id}",
                label="Reword",
                patch=FixPatch(block=BlockPatch(block_id=block_id, text="alpha")),
            )
        ],
    )


def _note(issue_id: str, where: str, problem: str = "Could be clearer") -> Issue:
    return Issue(issue_id=issue_id, where=where, span=(0.0, 1.0), problem=problem, source="reviewer")


def _reviewer(*issues: Issue) -> CheckResult:
    return CheckResult(name=REVIEWER_CHECK, passed=True, target="script_writer", issues=list(issues))


def _base(*, checks: list[CheckResult] | None = None, spots: list[Spot] | None = None) -> Proposal:
    pre = clip()
    script = good_script(pre)
    b1 = script.blocks[0]
    script.blocks = [b1, b1.model_copy(update={"block_id": "b2", "text": "beta quartz"})]
    checks = checks or []
    return Proposal(
        run_id=str(REF.id),
        version=1,
        source="agent",
        origin="agent",
        script=script,
        edit_plan=good_plan(pre),
        seg_contexts=[fresh_segment()],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=checks,
        flags=[],
        spots=spots or [],
        issues=issues_of(checks),
    )


async def _save_fix(
    monkeypatch: pytest.MonkeyPatch,
    base: Proposal,
    out: dict[str, Any],
    issues: list[Issue],
    rechecked: list[CheckResult] | None = None,
) -> Proposal | None:
    pre = clip()
    run = lifecycle._ref({**REF.__dict__, "pre": pre.model_dump(mode="json")})
    monkeypatch.setattr(review, "latest", AsyncMock(return_value=(REF.id, base)))
    monkeypatch.setattr(
        review, "_check_inputs", AsyncMock(return_value=("original", FixOptions(), pre.words, pre.segments))
    )
    # the mechanical checks are not under test here: the fixed draft rechecks to what the test says
    monkeypatch.setattr(review, "recheck", lambda *a, **k: list(rechecked or []))
    payload = {
        "script": base.script.model_dump(),
        "edit_plan": base.edit_plan.model_dump(),
        "seg_contexts": [s.model_dump() for s in base.seg_contexts],
        "transcript_ctx": base.transcript_ctx.model_dump(),
        "checks": [],
        "spots": [],
        **out,
    }
    conn = SimpleNamespace(execute=AsyncMock())
    return await review.save_fix(conn, run, base, SimpleNamespace(model_dump=lambda: payload), issues)  # type: ignore[arg-type]


def _script_with(base: Proposal, **texts: str | None) -> dict[str, Any]:
    """The base script with block texts replaced, or the block removed when the text is None."""
    blocks = [
        block.model_copy(update={"text": texts[block.block_id]}) if block.block_id in texts else block
        for block in base.script.blocks
        if not (block.block_id in texts and texts[block.block_id] is None)
    ]
    return base.script.model_copy(update={"blocks": blocks}).model_dump()


async def test_a1_1_a_fix_on_b2_keeps_the_answered_spot_on_b1(monkeypatch: pytest.MonkeyPatch) -> None:
    base = _base(spots=[_spot("spot_b1", "b1"), _spot("spot_b2", "b2")])
    out = {
        "script": _script_with(base, b2="quartz only"),
        # the fix graph regenerates spots: a new id for the untouched b1 must not replace the old one
        "spots": [_spot("spot_b1_again", "b1").model_dump(), _spot("spot_b2_new", "b2").model_dump()],
    }
    user_issue = Issue(where="b2", span=(0.0, 1.0), problem="shorter", source="user")

    saved = await _save_fix(monkeypatch, base, out, [user_issue])

    assert saved is not None and saved.origin == "fix"
    assert [spot.spot_id for spot in saved.spots] == ["spot_b1", "spot_b2_new"]
    # the answer is keyed by spot_id, so the choice given on v1 still applies on v2
    (b1, _) = answered(saved.spots, {"spot_b1": ("fix_b1", "user")})
    assert (b1.chosen_fix_id, b1.chosen_by) == ("fix_b1", "user")


async def test_a1_7_a_carried_spot_whose_block_the_fix_deleted_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = _base(spots=[_spot("spot_b1", "b1"), _spot("spot_b2", "b2")])
    user_issue = Issue(where="video", span=(0.0, 4.0), problem="drop the second line", source="user")

    saved = await _save_fix(monkeypatch, base, {"script": _script_with(base, b2=None)}, [user_issue])

    assert saved is not None
    assert [spot.spot_id for spot in saved.spots] == ["spot_b1"]
    # approve applies defaults to what is left; no spot points at a missing block, so no 500
    review._apply_default_fixes(saved, [(spot, spot.fixes[0]) for spot in saved.spots])


async def test_a1_3_free_text_with_no_cards_is_judged_by_no_new_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hard = CheckResult(
        name="no_repetition",
        passed=False,
        target="script_writer",
        issues=[
            Issue(
                issue_id="rep-b1",
                where="b1",
                span=(0.0, 1.0),
                problem="repeats",
                source="check",
                check="no_repetition",
            )
        ],
    )
    base = _base(checks=[hard, _reviewer(_note("n1", "b1"))])
    issues = review.fix_issues(base, {"instruction": "Make it friendlier", "issue_ids": []}, 4.0)
    assert [(issue.source, issue.where) for issue in issues] == [("user", "video")]
    out = {
        "script": _script_with(base, b2="friendlier quartz"),
        "checks": [_reviewer(_note("n1", "b1")).model_dump()],
    }

    # the unrelated hard card stays open (still failing) and the b1 note stays: neither blocks the save
    saved = await _save_fix(monkeypatch, base, out, issues, rechecked=[hard])

    assert saved is not None and saved.version == 2


async def test_a1_4_reviewer_ids_are_stable_and_merged_by_changed_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = review._rekeyed([_reviewer(_note("agent-7", "b1"))])[0].issues[0]
    again = review._rekeyed([_reviewer(_note("fix-3", "b1", "  could BE clearer "))])[0].issues[0]
    assert first.issue_id == again.issue_id == review.reviewer_issue_id(first)
    assert review.reviewer_issue_id(_note("x", "b2")) != first.issue_id

    base = _base(checks=[_reviewer(first, _note("old-b2", "b2"), _note("whole", "video"))])
    out = {
        "script": _script_with(base, b2="quartz only"),
        "checks": [
            _reviewer(
                _note("graph-b1", "b1", "Other wording"), _note("graph-b2", "b2", "Still long")
            ).model_dump()
        ],
    }
    user_issue = Issue(where="b2", span=(0.0, 1.0), problem="shorter", source="user")

    saved = await _save_fix(monkeypatch, base, out, [user_issue])

    assert saved is not None
    notes = [(i.where, i.problem, i.issue_id) for i in saved.issues if i.source == "reviewer"]
    # b1 untouched: the base note stays with its id; b2 changed: only the fix graph's note
    assert [(w, p) for w, p, _ in notes] == [
        ("b1", "Could be clearer"),
        ("video", "Could be clearer"),
        ("b2", "Still long"),
    ]
    assert notes[0][2] == first.issue_id


def _fixture() -> Proposal:
    return Proposal.model_validate(json.loads(_FIXTURE.read_text()))


def test_a1_5_changes_come_from_the_latest_version_with_origin() -> None:
    agent = _fixture()
    entries = [
        e.model_copy(update={"action": "cut"}) if e.seg_id == "seg_01" else e for e in agent.edit_plan.entries
    ]
    v1 = agent.model_copy(
        update={
            "version": 1,
            "origin": "agent",
            "edit_plan": agent.edit_plan.model_copy(update={"entries": entries}),
        }
    )
    fixed = [
        e.model_copy(update={"action": "keep"})
        if e.seg_id == "seg_01"
        else e.model_copy(update={"action": "cut"})
        if e.seg_id == "seg_05"
        else e
        for e in v1.edit_plan.entries
    ]
    v2 = v1.model_copy(
        update={
            "version": 2,
            "origin": "fix",
            "edit_plan": v1.edit_plan.model_copy(update={"entries": fixed}),
        }
    )

    listed = {change.change_id: change for change in changes(v1, v2)}

    assert (listed["seg_05"].origin, listed["seg_05"].undone) == ("fix", False)
    assert (listed["seg_01"].origin, listed["seg_01"].undone) == ("agent", True)


def test_a1_6_needs_you_counts_cards() -> None:
    hard = CheckResult(
        name="no_repetition",
        passed=False,
        target="script_writer",
        issues=[
            Issue(
                issue_id="rep-b1",
                where="b1",
                span=(0.0, 1.0),
                problem="repeats",
                source="check",
                check="no_repetition",
            )
        ],
    )
    soft = CheckResult(
        name="length_fit",
        passed=False,
        target="script_writer",
        issues=[
            Issue(
                issue_id="fit-b2",
                where="b2",
                span=(0.0, 1.0),
                problem="long",
                source="check",
                check="length_fit",
            )
        ],
    )
    checks = review._rekeyed([hard, soft, _reviewer(_note("n1", "b1"))])
    spots = answered([_spot("spot_b1", "b1"), _spot("spot_b2", "b2")], {"spot_b1": ("fix_b1", "user")})

    summary = needs_you_summary(issues_of(checks), spots)

    assert summary.model_dump() == {"blocking": 1, "questions": 1, "suggestions": 2}
