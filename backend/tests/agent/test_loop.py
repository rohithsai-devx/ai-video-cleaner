"""Lane L: the writer and editor share a turn budget and accept when the reviewer is stuck."""

import json
from typing import Any

from app.agent.agent import initial_state, to_output
from app.agent.run import fix_state
from app.contracts.pipeline import EditPlan, Issue, Proposal, TranscriptContext
from tests.agent.test_graph import REF, Scripted, _run, clip, fresh_segment, good_plan, good_script


class Sequenced(Scripted):
    """Scripted, with per-node p_yes sequences and a plan per editor turn."""

    def __init__(
        self, *, p_seq: dict[str, list[float]], plans: list[EditPlan] | None = None, **kw: Any
    ) -> None:
        super().__init__(p_yes={node: seq[0] for node, seq in p_seq.items()}, **kw)
        self.p_seq = {node: list(seq) for node, seq in p_seq.items()}
        self.plans = list(plans or [])

    def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
        if schema.__name__ == "Verdict":
            node = call.stage.split(":", 1)[1]
            seq = self.p_seq[node]
            assert isinstance(self.p_yes, dict)
            self.p_yes[node] = seq.pop(0) if len(seq) > 1 else seq[0]
        elif schema.__name__ in ("EditPlan", "PlanPatch") and self.plans:
            self.plan = self.plans.pop(0)
        return super().complete(call, messages, schema, tools)


def _plan(tag: str) -> EditPlan:
    plan = good_plan(clip())
    return plan.model_copy(update={"entries": [plan.entries[0].model_copy(update={"reasoning": tag})]})


def test_l1_three_flat_editor_turns_ship_the_highest_without_the_review_flag() -> None:
    pre = clip()
    bundle = Sequenced(
        script=good_script(pre),
        plan=_plan("v1"),
        plans=[_plan("v1"), _plan("v2"), _plan("v3")],
        p_seq={"script_writer": [0.95], "video_editor": [0.62, 0.65, 0.66]},
    )
    _, raw = _run(bundle, initial_state(REF, pre))
    out = to_output(raw)
    assert bundle.log.count("yes_no:video_editor") == 3
    assert [a.p_yes for a in raw["attempts_log"]["video_editor"]] == [0.62, 0.65, 0.66]
    assert out.edit_plan.entries[0].reasoning == "v3"
    assert "max_attempts" not in out.flags
    assert out.accepted is True


def test_l2_a_writer_failing_at_turn_4_still_leaves_the_editor_2_turns() -> None:
    pre = clip()
    bundle = Scripted(script=good_script(pre, text="alpha 99"), plan=good_plan(pre, speed=9.0), p_yes=0.99)
    _, raw = _run(bundle, initial_state(REF, pre))
    assert bundle.log.count("Script") == 4
    assert bundle.log.count("EditPlan") == 2
    assert "max_attempts" in raw["flags"]
    assert to_output(raw).accepted is False


def test_l3_stuck_below_the_floor_runs_out_of_turns_and_goes_to_review() -> None:
    pre = clip()
    bundle = Sequenced(
        script=good_script(pre),
        plan=good_plan(pre),
        p_seq={"script_writer": [0.95], "video_editor": [0.2, 0.2, 0.2]},
    )
    _, raw = _run(bundle, initial_state(REF, pre))
    assert bundle.log.count("EditPlan") == 5  # turns 2-6: 0.2 never counts as stuck
    assert "max_attempts" in raw["flags"]
    assert to_output(raw).accepted is False


def test_l4_a_user_issue_survives_3_turns_in_fix_with_ai() -> None:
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
    ask = Issue(issue_id="user-b1", where="b1", span=(0.0, 1.0), problem="name the plan", source="user")
    state = fix_state(REF, pre, proposal, [ask], voice="ai", fix_options=initial_state(REF, pre).fix_options)
    bundle = Scripted(script=proposal.script, plan=proposal.edit_plan, p_yes=0.1)
    _run(bundle, state)
    writer_calls = [m for m, name in zip(bundle.messages, bundle.schemas, strict=True) if name == "Script"]
    assert len(writer_calls) >= 4  # the seed's try has left the 3-try window by the last call
    body = json.loads(writer_calls[3][-1]["content"].split("\n\n", 1)[1])
    assert "name the plan" in [i["problem"] for i in body["block_history"]["b1"][-1]["issues"]]
