"""A fix must resolve the selected problem without moving failures to other items."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.contracts.pipeline import CheckResult, FixOptions, Issue, Proposal, TranscriptContext
from app.runs import lifecycle, review
from app.runs.checks import no_repetition
from app.runs.schemas import ProposalUpdate
from tests.agent.test_graph import REF, clip, fresh_segment, good_plan, good_script


def test_manual_save_accepts_split_scenes_but_rejects_changed_source_spans() -> None:
    plan = good_plan(clip())
    first = plan.entries[0]
    plan.entries = [first.model_copy(update={"src": (0, 2)}), first.model_copy(update={"src": (2, 4)})]
    base = Proposal(
        run_id=str(REF.id),
        version=2,
        source="user",
        script=good_script(clip()),
        edit_plan=plan,
        seg_contexts=[fresh_segment()],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[],
        flags=[],
    )
    update = ProposalUpdate(
        base_version=2,
        script=base.script.model_copy(deep=True),
        edit_plan=plan.model_copy(deep=True),
        seg_contexts=base.seg_contexts,
    )
    update.script.blocks[0].text = "A different line"
    update.edit_plan.entries[1].speed = 1.5
    review._check_trust(base, update)
    update.edit_plan.entries[1].src = (2, 3.5)
    with pytest.raises(review.EditNotAllowed):
        review._check_trust(base, update)


@pytest.mark.parametrize("end, accepted", [(4.001, True), (4.01, False)])
async def test_fix_save_uses_the_precise_preprocess_duration(
    monkeypatch: pytest.MonkeyPatch, end: float, accepted: bool
) -> None:
    pre = clip()
    pre.duration = 4.001
    pre.segments[0].end = pre.duration
    script = good_script(pre, text="alpha beta quartz")
    plan = good_plan(pre)
    plan.entries[0].src = (2.501, end)
    issue = Issue(where="b1", span=(0, 4.001), problem="too long", source="check", check="length_fit")
    base = Proposal(
        run_id=str(REF.id),
        version=1,
        source="agent",
        script=script,
        edit_plan=plan,
        seg_contexts=[fresh_segment()],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[CheckResult(name="length_fit", passed=False, target="script_writer", issues=[issue])],
        flags=[],
    )
    run = lifecycle._ref(
        {**REF.__dict__, "pre": pre.model_dump(mode="json"), "video_duration_s": Decimal("4.00")}
    )
    conn = SimpleNamespace(execute=AsyncMock())
    monkeypatch.setattr(review, "latest", AsyncMock(return_value=(REF.id, base)))
    monkeypatch.setattr(
        review, "_check_inputs", AsyncMock(return_value=("ai", FixOptions(), pre.words, pre.segments))
    )
    saved = await review.save_fix(conn, run, base, base, [issue])  # type: ignore[arg-type]
    assert (saved is not None) is accepted
    assert conn.execute.await_count == int(accepted)


def test_run_duration_falls_back_to_video_metadata_before_preprocessing() -> None:
    row = {**REF.__dict__, "pre": None, "video_duration_s": Decimal("4.00")}
    assert lifecycle._ref(row).duration_s == 4


@pytest.mark.parametrize("kind", ["partial", "moved", "reviewer", "reviewer_edited", "resolved"])
async def test_fix_saves_only_when_the_selected_problem_is_resolved(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    looped = "alpha beta gamma delta epsilon alpha beta gamma delta epsilon"
    script = good_script(clip(), text=looped, target_min=7, target_max=10)
    before = no_repetition(script)
    selected = before.issues
    after = no_repetition(
        script.model_copy(update={"blocks": [script.blocks[0].model_copy(update={"text": f"{looped} zeta"})]})
    )
    advisory: list[CheckResult] = []
    script_after = script
    if kind == "moved":
        selected = []
        after = after.model_copy(update={"issues": [after.issues[0].model_copy(update={"where": "b2"})]})
    elif kind == "reviewer":
        issue = Issue(
            issue_id="old-reviewer", where="b1", span=(0, 4), problem="Unnatural narration", source="reviewer"
        )
        before = CheckResult(name="reviewer", passed=True, target="script_writer", issues=[issue])
        after = CheckResult(name="no_repetition", passed=True, target="script_writer")
        selected = [issue]
        advisory = [
            before.model_copy(update={"issues": [issue.model_copy(update={"issue_id": "new-reviewer"})]})
        ]
    elif kind == "reviewer_edited":
        # The fix changed the flagged block and broke no check, but the reviewer still wants more.
        # A second opinion is not a gate: this must save as version 2.
        issue = Issue(
            issue_id="old-reviewer", where="b1", span=(0, 4), problem="Unnatural narration", source="reviewer"
        )
        before = CheckResult(name="reviewer", passed=True, target="script_writer", issues=[issue])
        after = CheckResult(name="no_repetition", passed=True, target="script_writer")
        selected = [issue]
        advisory = [
            before.model_copy(update={"issues": [issue.model_copy(update={"issue_id": "new-reviewer"})]})
        ]
        script_after = script.model_copy(
            update={"blocks": [script.blocks[0].model_copy(update={"text": "alpha beta gamma"})]}
        )
    elif kind == "resolved":
        after = CheckResult(name="no_repetition", passed=True, target="script_writer")
    base = Proposal(
        run_id=str(REF.id),
        version=1,
        source="agent",
        script=script,
        edit_plan=good_plan(clip()),
        seg_contexts=[],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[before],
        flags=[],
    )
    out = base.model_copy(update={"checks": advisory, "script": script_after})
    conn = SimpleNamespace(execute=AsyncMock())
    monkeypatch.setattr(review, "latest", AsyncMock(return_value=(REF.id, base)))
    monkeypatch.setattr(review, "_check_inputs", AsyncMock(return_value=("ai", FixOptions(), [], [])))
    monkeypatch.setattr(review, "recheck", lambda *args, **kwargs: [after])
    result = await review.save_fix(conn, REF, base, out, selected)  # type: ignore[arg-type]
    if kind in ("resolved", "reviewer_edited"):
        assert result is not None and result.version == 2
        conn.execute.assert_awaited_once()
    else:
        assert result is None
        conn.execute.assert_not_awaited()
