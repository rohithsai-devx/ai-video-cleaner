"""A fix must resolve the selected problem without moving failures to other items."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.contracts.agent_loop import Issue
from app.contracts.pipeline import CheckResult, FixOptions, Proposal, TranscriptContext
from app.runs import review
from app.runs.checks import length_fit
from tests.agent.test_graph import REF, clip, good_plan, good_script


@pytest.mark.parametrize("kind", ["partial", "moved", "reviewer", "resolved"])
async def test_fix_saves_only_when_the_selected_problem_is_resolved(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    script = good_script(clip(), text="alpha beta", target_min=7, target_max=10)
    before = length_fit(script, 2)
    selected = before.issues
    after = length_fit(
        script.model_copy(
            update={"blocks": [script.blocks[0].model_copy(update={"text": "alpha beta gamma delta"})]}
        ),
        2,
    )
    advisory: list[CheckResult] = []
    if kind == "moved":
        selected = []
        after = after.model_copy(update={"issues": [after.issues[0].model_copy(update={"where": "b2"})]})
    elif kind == "reviewer":
        issue = Issue(
            issue_id="old-reviewer", where="b1", span=(0, 4), problem="Unnatural narration", source="reviewer"
        )
        before = CheckResult(name="reviewer", passed=True, target="script_writer", issues=[issue])
        after = CheckResult(name="length_fit", passed=True, target="script_writer")
        selected = [issue]
        advisory = [
            before.model_copy(update={"issues": [issue.model_copy(update={"issue_id": "new-reviewer"})]})
        ]
    elif kind == "resolved":
        after = CheckResult(name="length_fit", passed=True, target="script_writer")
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
    out = base.model_copy(update={"checks": advisory})
    conn = SimpleNamespace(execute=AsyncMock())
    monkeypatch.setattr(review, "latest", AsyncMock(return_value=(REF.id, base)))
    monkeypatch.setattr(review, "_check_inputs", AsyncMock(return_value=("ai", FixOptions(), [], [])))
    monkeypatch.setattr(review, "recheck", lambda *args, **kwargs: [after])
    result = await review.save_fix(conn, REF, base, out, selected)  # type: ignore[arg-type]
    if kind == "resolved":
        assert result is not None and result.version == 2
        conn.execute.assert_awaited_once()
    else:
        assert result is None
        conn.execute.assert_not_awaited()
