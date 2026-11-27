"""Draft revisions, reviewer selection, and Fix with AI seeding."""

import json
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langgraph.runtime import Runtime

from app.agent.agent import initial_state, to_output
from app.agent.nodes.orchestrator import _results, best, judge
from app.agent.nodes.script_writer import SCRIPT_WRITER
from app.agent.nodes.video_editor import VIDEO_EDITOR_NODE, video_editor
from app.agent.revise import RETRY_PATCH, PlanPatch, ScriptPatch, merge_plan, merge_script, run_node
from app.agent.run import fix_node, fix_state
from app.agent.state import Ctx
from app.contracts.pipeline import (
    Attempt,
    BlockPatch,
    CheckResult,
    EditPlan,
    FixOptions,
    Issue,
    IssueItem,
    Proposal,
    Script,
    TranscriptContext,
)
from app.providers.errors import InvalidResponse
from app.runs.packet import packet_for
from app.runs.review import fix_issues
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


def _runtime(bundle: Any, reviewer: Any = None, speak: Any = None) -> Runtime[Ctx]:
    return cast(
        Runtime[Ctx],
        SimpleNamespace(context=Ctx(bundle=bundle, workspace_id="ws", reviewer=reviewer, speak=speak)),
    )


def _state(**update: Any) -> Any:
    pre = clip()
    base = initial_state(REF, pre, voice="ai").model_copy(
        update={"transcript_ctx": TranscriptContext(steps=[], key_terms=[], drops=[])}
    )
    return base.model_copy(update=update)


def test_the_original_voice_editor_does_not_speak() -> None:
    pre = clip()

    def speak(_text: str) -> float:
        raise AssertionError("original voice must not be spoken")

    state = _state(voice="original", script=good_script(pre), seg_contexts=[fresh_segment()])
    bundle = Scripted(script=good_script(pre), plan=good_plan(pre))
    video_editor(state, _runtime(bundle, speak=speak))
    body = json.loads(bundle.messages[-1][1]["content"])
    assert "narration_s" not in body


def test_attempt_one_sends_system_and_task_only() -> None:
    state = _state()
    bundle = _Recorder(good_script(state.pre))
    run_node(SCRIPT_WRITER, state, _runtime(bundle))
    (_call, messages, schema) = bundle.calls[0]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert schema.__name__ == "Script"


def test_retry_sends_the_draft_and_each_focus_block_history() -> None:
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
    assert body["open_issues"] == []  # every issue here names a block: it lives in that block's history
    tries = body["block_history"]["b1"]
    assert [[i["problem"] for i in t["issues"]] for t in tries] == [["old problem"], ["too short"]]
    assert set(tries[-1]) == {"text", "measured_s", "picture_s", "hold_s", "issues"}
    # Each issue keeps where it points, so a patch can be scoped to it (an entry's seg_id included).
    assert [i["where"] for t in tries for i in t["issues"]] == ["b1", "b1"]
    assert "fail" not in RETRY_PATCH.casefold() and "attempt" not in RETRY_PATCH.casefold()


def test_script_retry_applies_a_patch_addressed_by_scene_id() -> None:
    pre = clip()
    first = good_script(pre).blocks[0]
    other = first.model_copy(
        update={"block_id": "b2", "seg_ids": ["s2"], "text": "leave me", "source_span": (4.0, 8.0)}
    )
    draft = Script(blocks=[first, other])
    log = [
        Attempt(
            n=1,
            draft=draft.model_dump(mode="json"),
            issues=[_issue("s1", "rewrite this scene")],
            score=0.5,
        )
    ]
    patch = ScriptPatch(
        blocks=[
            BlockPatch(block_id="b1", text="new words for the scene"),
            BlockPatch(block_id="b2", text="should not apply"),
        ]
    )
    result = run_node(SCRIPT_WRITER, _state(attempts_log={"script_writer": log}), _runtime(_Recorder(patch)))
    assert isinstance(result, Script)
    assert result.blocks[0].text == "new words for the scene"
    assert result.blocks[1].text == "leave me"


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
        edit_plan=good_plan(pre, seconds=1),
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
    assert raw["edit_plan"] == proposal.edit_plan
    assert "EditPlan" not in bundle.log


def test_plan_patch_identifies_one_entry_inside_a_split_scene() -> None:
    original = good_plan(clip()).entries[0]
    plan = EditPlan(
        entries=[
            original.model_copy(update={"src": (0, 1)}),
            original.model_copy(update={"src": (1, 2), "action": "cut", "block_id": None}),
            original.model_copy(update={"src": (2, 4)}),
        ]
    )
    patch = PlanPatch.model_validate(
        {"entries": [{"entry_index": 1, "seg_id": "s1", "src": [1, 2], "action": "keep", "block_id": "b1"}]}
    )
    result = merge_plan(plan, patch)
    assert isinstance(result, EditPlan)
    assert result.entries[1].action == "keep"
    assert result.entries[0] == plan.entries[0] and result.entries[2] == plan.entries[2]
    with pytest.raises(InvalidResponse):
        merge_plan(plan, PlanPatch.model_validate({"entries": [{"seg_id": "s1", "action": "keep"}]}))


def test_fix_instruction_scopes_a_chosen_problem_and_alone_is_whole_video() -> None:
    pre = clip()
    selected = _issue("b1", "too long")
    proposal = Proposal(
        run_id=str(REF.id),
        version=1,
        source="agent",
        script=good_script(pre),
        edit_plan=good_plan(pre),
        seg_contexts=[],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[],
        flags=[],
        issues=[selected],
    )
    issues = fix_issues(
        proposal, {"instruction": "shorten it", "issue_ids": [selected.issue_id]}, pre.duration
    )
    assert issues[0] == selected
    assert issues[-1].where == "b1" and not issues[-1].structural
    # free text with no chosen cards is a whole-video request, not every open card (A1-3)
    alone = fix_issues(proposal, {"instruction": "shorten it", "issue_ids": []}, pre.duration)
    assert [(i.source, i.where, i.structural) for i in alone] == [("user", "video", True)]


def test_plan_patch_cannot_change_another_block_on_the_same_scene() -> None:
    first = good_plan(clip()).entries[0].model_copy(update={"src": (0, 2)})
    plan = EditPlan(entries=[first, first.model_copy(update={"src": (2, 4), "block_id": "b2"})])
    seed = Attempt(n=0, draft=plan.model_dump(mode="json"), issues=[_issue("b1", "too short")], score=-1)
    patch = PlanPatch.model_validate({"entries": [{"seg_id": "s1", "entry_index": 1, "action": "cut"}]})
    result = run_node(
        VIDEO_EDITOR_NODE,
        _state(script=good_script(clip()), attempts_log={"video_editor": [seed]}),
        _runtime(_Recorder(patch)),
    )
    assert result == plan


def test_a_rewritten_line_goes_back_to_the_editor_before_the_old_clip_is_kept() -> None:
    from app.agent.nodes.orchestrator import _edit_after_script

    script = good_script(clip())
    previous = script.model_dump(mode="json")
    previous["blocks"][0]["text"] = "alpha beta extra"
    same = script.model_dump(mode="json")
    state = _state(
        script=script,
        edit_plan=good_plan(clip()),
        seg_contexts=[fresh_segment()],
        clip_seconds={"b1": 1.0},
    )
    rewritten = _edit_after_script(
        state,
        {
            "attempts_log": {
                "script_writer": [
                    Attempt(n=1, draft=previous, issues=[], score=1.0),
                    Attempt(n=2, draft=same, issues=[], score=1.0),
                ]
            }
        },
    )
    unchanged = _edit_after_script(
        state,
        {
            "attempts_log": {
                "script_writer": [
                    Attempt(n=1, draft=same, issues=[], score=1.0),
                    Attempt(n=2, draft=same, issues=[], score=1.0),
                ]
            }
        },
    )
    assert rewritten.goto == "video_editor"
    assert unchanged.goto == "orchestrator"


def test_renamed_script_block_rebuilds_incompatible_plan_and_cannot_render_silence() -> None:
    from app.agent.nodes.orchestrator import _edit_after_script
    from app.runs.checks import edl_covers_script
    from app.runs.timeline import narrated_units

    script = good_script(clip())
    script.blocks[0].block_id = "b9"
    plan = good_plan(clip())
    assert not edl_covers_script(script, plan, segments=[], drops=[]).passed
    state = _state(script=script, edit_plan=plan, seg_contexts=[fresh_segment()])
    command = _edit_after_script(state, {"attempts_log": {}})
    assert command.goto == "video_editor"
    assert isinstance(command.update, dict) and command.update["edit_plan"] is None
    plan.entries[0].block_id = "b9"
    assert edl_covers_script(script, plan, segments=[], drops=[]).passed
    units = narrated_units(plan.entries, state.seg_contexts, {"b9": 1}, 30, bounds={}, drops=[])
    assert [unit.audio for unit in units] == ["clip"]


def test_all_cut_block_keeps_its_existing_plan_as_the_repair_draft() -> None:
    from app.agent.nodes.orchestrator import _edit_after_script

    plan = good_plan(clip())
    plan.entries[0].action = "cut"
    state = _state(script=good_script(clip()), edit_plan=plan, seg_contexts=[fresh_segment()])
    command = _edit_after_script(state, {"attempts_log": {}})
    assert command.goto == "video_editor"
    assert isinstance(command.update, dict)
    assert "edit_plan" not in command.update
    seed = command.update["attempts_log"]["video_editor"][0]
    assert seed.n == 0 and seed.draft == plan.model_dump(mode="json")


def test_fix_seed_is_not_a_turn() -> None:
    pre = clip()
    proposal = Proposal(
        run_id=str(REF.id),
        version=1,
        source="agent",
        script=good_script(pre),
        edit_plan=good_plan(pre, seconds=1),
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
    bundle = Scripted(script=proposal.script, plan=proposal.edit_plan, p_yes=0.1)
    _, raw = _run(bundle, state)
    assert state.attempts_log["script_writer"][0].n == 0
    # 4 writer turns beyond the seed: 6 turns less the 2 the editor keeps.
    assert len([a for a in raw["attempts_log"]["script_writer"] if a.n > 0]) == 4


def test_best_attempt_wins_at_the_cap_not_the_last() -> None:
    log = [
        Attempt(n=1, draft={"v": 1}, issues=[], score=0.5),
        Attempt(n=2, draft={"v": 2}, issues=[], score=0.9),
        Attempt(n=3, draft={"v": 3}, issues=[], score=0.7),
    ]
    assert best(log).n == 2
    assert best([*log[:2], Attempt(n=3, draft={}, issues=[], score=0.9)]).n == 2  # earlier wins ties


def _attempts(rows: list[tuple[int, str, float, float | None]]) -> list[Attempt]:
    return [Attempt(n=n, draft={"draft": d}, issues=[], score=sc, p_yes=p) for n, d, sc, p in rows]


def test_best_ranks_a_draft_by_its_worst_known_score_excel_570() -> None:
    """excel-570: n=2 passed the script stage (0.999, p 0.72) but the same draft failed hold_bounded
    once a plan existed (n=3, n=5: 0.908). n=4 was never seen failing, so it ships."""
    log = _attempts(
        [(1, "a", 0.799, None), (2, "b", 0.999, 0.72), (3, "b", 0.908091, None), (4, "c", 0.999, 0.58)]
        + [(5, "b", 0.908091, None)]
    )
    assert best(log).n == 4


def test_best_ranks_a_draft_by_its_worst_known_score_premiere_450() -> None:
    log = _attempts(
        [
            (1, "a", 1.0, 0.08),
            (2, "b", 1.0, 0.72),
            (3, "b", 0.9, None),
            (4, "c", 1.0, 0.28),
            (5, "b", 0.9, None),
        ]
    )
    assert best(log).n == 4


def test_a_seeds_unscored_marker_does_not_sink_the_same_draft() -> None:
    log = [Attempt(n=0, draft={"v": 1}, issues=[], score=-1.0), *_attempts([(1, "x", 0.5, None)])]
    log.append(Attempt(n=2, draft={"v": 1}, issues=[], score=0.9))
    assert best(log).n == 2


def _key_terms_failed(terms: list[str]) -> CheckResult:
    grouped = Issue(
        issue_id="kt",
        where="script",
        span=(0.0, 4.0),
        problem="The narration never says terms the speaker said, in 2 parts.",
        source="check",
        check="key_terms_kept",
        items=[
            IssueItem(where="b1", span=(0.0, 2.0), detail=", ".join(terms[:4])),
            IssueItem(where="b2", span=(2.0, 4.0), detail=", ".join(terms[4:])),
        ],
    )
    return CheckResult(name="key_terms_kept", passed=False, target="script_writer", issues=[grouped])


def _logged(command: Any) -> list[Attempt]:
    assert isinstance(command.update, dict)
    return command.update["attempts_log"]["script_writer"]


def test_missing_key_terms_ride_along_on_a_writer_redo_capped_at_five() -> None:
    from app.agent.nodes.orchestrator import _redo

    hold = _issue("b1", "The picture freezes for 2.6 s while the narration finishes.")
    results = [
        CheckResult(name="hold_bounded", passed=False, target="script_writer", issues=[hold]),
        _key_terms_failed(["t1", "t2", "t3", "t4", "t5", "t6", "t7"]),
    ]
    state = _state(script=good_script(clip()), seg_contexts=[fresh_segment()], stage="script")
    command = _redo(state, "script_writer", [hold], results, None, _runtime(None))
    (attempt,) = _logged(command)
    assert attempt.issues[0] == hold
    (terms,) = [issue for issue in attempt.issues if issue.check == "key_terms_kept"]
    assert [item.detail for item in terms.items] == ["t1, t2, t3, t4", "t5"]
    # a scoped Fix with AI may not reword other blocks, so no terms ride along there
    scoped = _redo(
        state.model_copy(update={"fix_scope": ["b1"]}), "script_writer", [hold], results, None, _runtime(None)
    )
    assert [issue.check for issue in _logged(scoped)[-1].issues] == [None]


def test_stuck_does_not_pick_a_draft_known_to_fail_later() -> None:
    from app.agent.nodes.orchestrator import _stuck

    reviewed = _attempts([(2, "a", 0.999, 0.6), (3, "b", 0.999, 0.62), (4, "c", 0.999, 0.61)])
    chosen = _stuck(reviewed)
    assert chosen is not None and chosen.n == 3
    # draft b also failed a plan-stage check (unreviewed, so it does not break the reviewed streak)
    chosen = _stuck([*_attempts([(1, "b", 0.9, None)]), *reviewed])
    assert chosen is not None and chosen.n == 4


def test_capped_writer_ships_its_best_script() -> None:
    """Graph level: 3 failing writer drafts; the second scores best and is the one that ships."""
    pre = clip()
    bad = good_script(pre, text="alpha 99 88")
    better = good_script(pre, text="alpha zeta")  # fails one check, not two

    class Drafts(Scripted):
        def __init__(self) -> None:
            super().__init__(script=bad, plan=good_plan(pre), p_yes=0.99)
            self.order = [bad, better, bad, bad]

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


def test_fix_with_ai_judges_a_speed_up_as_the_viewers_draft() -> None:
    from app.runs.checks import recheck

    pre = clip()
    script = good_script(pre)
    plan = good_plan(pre, speed=1.5)
    plan.entries[0].action = "speed"
    options = FixOptions(slow_parts=False)
    contexts = [fresh_segment()]
    transcript = TranscriptContext(steps=[], key_terms=[], drops=[])
    agent = recheck(
        script, plan, contexts, transcript, pre.words, pre.segments, pre.duration, "ai", 2.0, options, "agent"
    )
    user = recheck(
        script, plan, contexts, transcript, pre.words, pre.segments, pre.duration, "ai", 2.0, options, "user"
    )
    assert next(check for check in agent if check.name == "fix_options_respected").passed is False
    assert next(check for check in user if check.name == "fix_options_respected").passed is True

    proposal = Proposal(
        run_id=str(REF.id),
        version=1,
        source="user",
        script=script,
        edit_plan=plan,
        seg_contexts=contexts,
        transcript_ctx=transcript,
        checks=[],
        flags=[],
    )
    state = fix_state(REF, pre, proposal, [_issue("b1", "shorten")], voice="ai", fix_options=options)
    state = state.model_copy(update={"script": script, "edit_plan": plan, "stage": "edit"})
    judged = _results(state, packet_for(state))
    assert next(check for check in judged if check.name == "fix_options_respected").passed is True
    proposed = initial_state(REF, pre, voice="ai", fix_options=options).model_copy(
        update={
            "script": script,
            "edit_plan": plan,
            "stage": "edit",
            "seg_contexts": contexts,
            "transcript_ctx": transcript,
        }
    )
    again = _results(proposed, packet_for(proposed))
    assert next(check for check in again if check.name == "fix_options_respected").passed is False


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
