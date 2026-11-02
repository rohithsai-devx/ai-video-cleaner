"""Draft revisions, reviewer selection, and Fix with AI seeding."""

import json
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langgraph.runtime import Runtime

from app.agent.agent import initial_state, to_output
from app.agent.nodes.orchestrator import best, judge
from app.agent.nodes.script_writer import SCRIPT_WRITER
from app.agent.nodes.video_editor import VIDEO_EDITOR_NODE
from app.agent.revise import RETRY_PATCH, PlanPatch, ScriptPatch, merge_script, run_node
from app.agent.run import fix_node, fix_state
from app.agent.state import Ctx
from app.contracts.agent_loop import Attempt, Issue
from app.contracts.pipeline import BlockPatch, EditPlan, Proposal, Script, TranscriptContext
from app.runs.packet import packet_for
from tests.agent.test_graph import REF, Scripted, _run, clip, fresh_segment, good_plan, good_script


def _issue(where: str, problem: str, *, structural: bool = False) -> Issue:
    return Issue(
        issue_id=f"id-{where}-{problem}",
        where=where,
        span=(0.0, 1.0),
        problem=problem,
        source="check",
        structural=structural,
    )


class _Recorder:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[tuple[Any, list[dict[str, str]], type[Any]]] = []

    def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
        self.calls.append((call, messages, schema))
        return self.answer


def _runtime(bundle: Any, reviewer: Any = None) -> Runtime[Ctx]:
    return cast(
        Runtime[Ctx], SimpleNamespace(context=Ctx(bundle=bundle, workspace_id="ws", reviewer=reviewer))
    )


def _state(**update: Any) -> Any:
    pre = clip()
    base = initial_state(REF, pre, voice="ai").model_copy(
        update={"transcript_ctx": TranscriptContext(steps=[], key_terms=[], drops=[])}
    )
    return base.model_copy(update=update)


def test_attempt_one_sends_system_and_task_only() -> None:
    state = _state()
    bundle = _Recorder(good_script(state.pre))
    run_node(SCRIPT_WRITER, state, _runtime(bundle))
    (_call, messages, schema) = bundle.calls[0]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert schema.__name__ == "Script"


def test_retry_sends_one_consolidated_message_with_the_draft_and_exactly_the_open_issues() -> None:
    pre = clip()
    draft = good_script(pre)
    resolved = _issue("b1", "old problem")
    still_open = _issue("b1", "too short")
    log = [
        Attempt(n=1, draft=draft.model_dump(mode="json"), issues=[resolved], score=0.5),
        Attempt(n=2, draft=draft.model_dump(mode="json"), issues=[still_open], score=0.6),
    ]
    state = _state(attempts_log={"script_writer": log})
    first = _Recorder(draft)
    run_node(SCRIPT_WRITER, _state(), _runtime(first))
    bundle = _Recorder(ScriptPatch(blocks=[]))
    run_node(SCRIPT_WRITER, state, _runtime(bundle))
    (_call, messages, schema) = bundle.calls[0]
    assert [m["role"] for m in messages] == ["system", "user", "user"]
    assert messages[:2] == first.calls[0][1]  # byte-identical prefix: prompt cache hits
    assert schema is ScriptPatch
    retry = messages[2]["content"]
    assert retry.startswith(RETRY_PATCH)
    body = json.loads(retry.split("\n\n", 1)[1])
    assert body["current_draft"] == draft.model_dump(mode="json")
    assert [i["problem"] for i in body["open_issues"]] == ["too short"]
    assert "fail" not in RETRY_PATCH.casefold() and "attempt" not in RETRY_PATCH.casefold()


def test_structural_issue_asks_for_the_full_draft_without_merge() -> None:
    pre = clip()
    draft = good_script(pre)
    log = [
        Attempt(
            n=1, draft=draft.model_dump(mode="json"), issues=[_issue("b1", "x", structural=True)], score=0
        )
    ]
    bundle = _Recorder(draft)
    run_node(SCRIPT_WRITER, _state(attempts_log={"script_writer": log}), _runtime(bundle))
    assert bundle.calls[0][2].__name__ == "Script"


def test_patch_that_omits_a_block_leaves_it_byte_identical() -> None:
    pre = clip()
    script = good_script(pre)
    two = script.model_copy(
        update={
            "blocks": [
                script.blocks[0],
                script.blocks[0].model_copy(update={"block_id": "b2", "text": "beta"}),
            ]
        }
    )
    merged = merge_script(two, ScriptPatch(blocks=[BlockPatch(block_id="b2", text="beta gamma")]))
    assert merged.model_dump_json(include={"blocks": {0}}) == two.model_dump_json(include={"blocks": {0}})
    assert merged.blocks[1].text == "beta gamma"  # type: ignore[attr-defined]


def test_retry_ignores_changes_to_passing_blocks() -> None:
    script = good_script(clip())
    script.blocks.append(script.blocks[0].model_copy(update={"block_id": "b2"}))
    attempt = Attempt(n=1, draft=script.model_dump(mode="json"), issues=[_issue("b1", "short")], score=0)
    patch = ScriptPatch(
        blocks=[BlockPatch(block_id="b1", text="fixed"), BlockPatch(block_id="b2", text="oops")]
    )
    result = run_node(
        SCRIPT_WRITER, _state(attempts_log={"script_writer": [attempt]}), _runtime(_Recorder(patch))
    )
    assert isinstance(result, Script)
    assert result.blocks[0].text == "fixed"
    assert result.blocks[1].model_dump_json() == script.blocks[1].model_dump_json()


@pytest.mark.parametrize("assigned", [True, False])
def test_plan_retry_limits_changes_to_the_affected_block(assigned: bool) -> None:
    plan = good_plan(clip())
    plan.entries.append(plan.entries[0].model_copy(update={"seg_id": "s2", "block_id": "b2"}))
    if not assigned:
        plan.entries[0] = plan.entries[0].model_copy(update={"action": "cut", "block_id": None})
    attempt = Attempt(n=1, draft=plan.model_dump(mode="json"), issues=[_issue("b1", "short")], score=0)
    patch = PlanPatch.model_validate(
        {"entries": [{"seg_id": "s1", "action": "speed", "speed": 2}, {"seg_id": "s2", "action": "cut"}]}
    )
    result = run_node(
        VIDEO_EDITOR_NODE,
        _state(script=good_script(clip()), attempts_log={"video_editor": [attempt]}),
        _runtime(_Recorder(patch)),
    )
    assert isinstance(result, EditPlan)
    assert result.entries[0].speed == 2
    assert result.entries[1].model_dump_json() == plan.entries[1].model_dump_json()


def test_capped_script_advice_survives_editor_acceptance() -> None:
    pre = clip()
    bundle = Scripted(
        script=good_script(pre), plan=good_plan(pre), p_yes={"script_writer": 0.1, "video_editor": 0.9}
    )
    _, raw = _run(bundle, initial_state(REF, pre))
    out = to_output(raw)
    assert any(issue.source == "reviewer" for check in out.checks for issue in check.issues)


def test_successful_fix_runs_the_spot_writer() -> None:
    pre = clip()
    proposal = Proposal(
        run_id=str(REF.id),
        version=1,
        source="agent",
        script=good_script(pre),
        edit_plan=good_plan(pre),
        seg_contexts=[fresh_segment()],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[],
        flags=[],
    )
    state = fix_state(
        REF,
        pre,
        proposal,
        [_issue("b1", "short")],
        voice="ai",
        fix_options=initial_state(REF, pre).fix_options,
    )
    bundle = Scripted(script=proposal.script, plan=proposal.edit_plan, p_yes=0.9)
    _, raw = _run(bundle, state)
    assert to_output(raw).accepted
    assert bundle.log.count("SpotIdeas") == 1


def test_best_attempt_wins_at_the_cap_not_the_last() -> None:
    log = [
        Attempt(n=1, draft={"v": 1}, issues=[], score=0.5),
        Attempt(n=2, draft={"v": 2}, issues=[], score=0.9),
        Attempt(n=3, draft={"v": 3}, issues=[], score=0.7),
    ]
    assert best(log).n == 2
    assert best([*log[:2], Attempt(n=3, draft={}, issues=[], score=0.9)]).n == 2  # earlier wins ties


def test_capped_writer_ships_its_best_script() -> None:
    """Graph level: 3 failing writer drafts; the second scores best and is the one that ships."""
    pre = clip()
    bad = good_script(pre, text="alpha 99 88")
    better = good_script(pre, text="alpha zeta")  # fails one check, not two

    class Drafts(Scripted):
        def __init__(self) -> None:
            super().__init__(script=bad, plan=good_plan(pre), p_yes=0.99)
            self.order = [bad, better, bad]

        def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
            if schema.__name__ in ("Script", "ScriptPatch"):
                self.script = self.order.pop(0)
            return super().complete(call, messages, schema, tools)

    from tests.agent.test_graph import _run

    bundle = Drafts()
    _compiled, raw = _run(bundle, initial_state(REF, pre))
    assert len(raw["attempts_log"]["script_writer"]) >= 3
    script = raw["script"]
    text = script.blocks[0].text if hasattr(script, "blocks") else script["blocks"][0]["text"]
    assert text == better.blocks[0].text


def test_reviewer_uses_the_configured_reviewer_bundle_without_authorship_wording() -> None:
    state = _state(script=good_script(clip()), stage="script")
    writer = _Recorder(None)
    reviewer = _Recorder(SimpleNamespace(p_yes=0.9, issues=[]))
    judge(state, packet_for(state), "script_writer", _runtime(writer, reviewer))
    assert writer.calls == [] and len(reviewer.calls) == 1
    text = json.dumps(reviewer.calls[0][1]).casefold()
    for word in ("you wrote", "your draft", "your own", "gpt-6", "luna", "written by"):
        assert word not in text


def test_reviewer_model_defaults_to_a_different_model_than_the_writer() -> None:
    from app.shared.config import Settings

    settings = Settings.model_validate({"database_url_api": "postgresql://x", "jwt_secret": "x" * 32})
    assert settings.reviewer_model == "gpt-6-sol" != settings.openai_chat_model


def test_fix_seeds_the_chosen_node_with_the_current_draft_and_the_issues() -> None:
    pre = clip()
    proposal = Proposal(
        run_id=str(REF.id),
        version=2,
        source="user",
        script=good_script(pre),
        edit_plan=good_plan(pre),
        seg_contexts=[],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[],
        flags=[],
    )
    block = proposal.script.blocks[0].block_id
    issues = [_issue(block, "too short")]
    assert fix_node(proposal, issues, "ai") == "script_writer"
    assert fix_node(proposal, issues, "original") == "video_editor"  # never the words
    state = fix_state(REF, pre, proposal, issues, voice="ai", fix_options=initial_state(REF, pre).fix_options)
    (seed,) = state.attempts_log["script_writer"]
    assert seed.draft == proposal.script.model_dump(mode="json") and seed.issues == issues
    assert state.script is None and state.stage == "script"
