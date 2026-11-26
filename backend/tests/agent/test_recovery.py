"""Reference validation, measured estimates, and local model-response recovery."""

import json
from typing import Any

import httpx
import pytest

from app.agent.agent import initial_state, to_output
from app.agent.nodes.orchestrator import _results
from app.agent.nodes.script_writer import SCRIPT_WRITER, script_writer
from app.agent.nodes.spot_writer import spot_writer
from app.agent.nodes.video_editor import VIDEO_EDITOR_NODE
from app.agent.nodes.vlm_context import vlm_context
from app.agent.revise import PlanPatch, run_node
from app.contracts.pipeline import Attempt, EditPlan, Issue
from app.providers.bundle import build
from app.providers.errors import InvalidResponse, NodeRetriesExhausted, ProviderError
from app.providers.openai import _parse
from app.runs.checks import edl_valid
from app.runs.packet import packet_for
from tests.agent.test_graph import REF, Scripted, _run, clip, fresh_segment, good_plan, good_script
from tests.agent.test_revise import _Recorder, _runtime, _state
from tests.providers.test_bundle import _chat, _settings


def test_invalid_scene_references_are_reported_before_content_grading() -> None:
    script = good_script(clip(), text='"99"')
    script.blocks[0].seg_ids = ["1"]
    state = _state(script=script, seg_contexts=[fresh_segment()], stage="script")
    results = _results(state, packet_for(state))
    assert [r.name for r in results] == ["script_references"]
    issue = results[0].issues[0]
    assert issue.where == "b1" and issue.structural
    assert "s1" in issue.fix and "no narration" not in issue.problem


def test_writer_uses_word_count_instead_of_the_models_duration() -> None:
    state = _state()
    script = good_script(clip(), text="alpha beta")
    script.blocks[0].est_dur = 99
    result = script_writer(state, _runtime(_Recorder(script)))["script"]
    assert result.blocks[0].est_dur == 1


@pytest.mark.parametrize("recover", [True, False])
def test_invalid_output_retries_only_its_node_with_validation_feedback(recover: bool) -> None:
    class Responses(_Recorder):
        def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
            self.calls.append((call, messages, schema))
            if not recover or len(self.calls) < 3:
                raise InvalidResponse("blocks is required", '{"wrong": []}')
            return self.answer

    bundle = Responses(good_script(clip()))
    if recover:
        run_node(SCRIPT_WRITER, _state(), _runtime(bundle))
    else:
        with pytest.raises(NodeRetriesExhausted):
            run_node(SCRIPT_WRITER, _state(), _runtime(bundle))
    assert len(bundle.calls) == 3
    assert all(call[0].stage == "script_writer" for call in bundle.calls)
    assert "blocks is required" in bundle.calls[1][1][-1]["content"]
    assert '{"wrong": []}' in bundle.calls[1][1][-1]["content"]


@pytest.mark.parametrize("malformed", [True, False])
def test_spot_failure_preserves_the_completed_draft_without_restarting_prior_nodes(malformed: bool) -> None:
    class BrokenSpots(Scripted):
        attempts = 0

        def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
            if schema.__name__ == "SpotIdeas":
                self.attempts += 1
                if malformed:
                    raise InvalidResponse("patch needs exactly one target", "{}")
                raise ProviderError("provider timed out", retryable=True)
            return super().complete(call, messages, schema, tools)

    bundle = BrokenSpots(script=good_script(clip()), plan=good_plan(clip()), p_yes=0.9)
    _, raw = _run(bundle, initial_state(REF, clip()))
    out = to_output(raw)
    assert out.script.blocks and out.edit_plan.entries
    assert bundle.attempts == 3
    assert bundle.log.count("Script") == bundle.log.count("EditPlan") == 1
    assert "spot_generation_failed" in out.flags and not out.accepted


def test_authentication_failure_is_not_retried() -> None:
    class Rejected(_Recorder):
        def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
            self.calls.append((call, messages, schema))
            raise ProviderError("provider returned 401", retryable=False)

    bundle = Rejected(None)
    with pytest.raises(ProviderError, match="401"):
        run_node(SCRIPT_WRITER, _state(), _runtime(bundle))
    assert len(bundle.calls) == 1


def test_a_capped_draft_is_never_auto_approved_after_later_stages_pass() -> None:
    bundle = Scripted(script=good_script(clip()), plan=good_plan(clip()), p_yes=0.9)
    _, raw = _run(bundle, initial_state(REF, clip()).model_copy(update={"flags": ["max_attempts"]}))
    assert raw["stage"] == "done"
    assert not to_output(raw).accepted


def test_a_real_invalid_spot_response_is_repaired_and_traced() -> None:
    requests: list[httpx.Request] = []
    traces = []
    invalid = {
        "spots": [
            {
                "span": [0, 4],
                "question": "Keep this?",
                "fixes": [
                    {
                        "label": "Keep",
                        "patch": {
                            "entry": {"seg_id": "s1", "action": "keep"},
                            "block": {"block_id": "b1", "text": "alpha"},
                        },
                    }
                ],
            }
        ]
    }

    def response(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=_chat(invalid if len(requests) == 1 else {"spots": []}))

    providers = build(_settings(), transport=httpx.MockTransport(response), recorder=traces.append)
    result = spot_writer(_state(script=good_script(clip()), edit_plan=good_plan(clip())), _runtime(providers))
    assert result["spots"] == [] and len(requests) == 2
    correction = json.loads(requests[1].content)["messages"][-1]["content"]
    assert "at most one target" in correction
    assert traces[0].error and "at most one target" in traces[0].error
    assert not traces[0].ok and traces[1].ok and traces[1].error is None


@pytest.mark.parametrize("malformed", [True, False])
def test_vision_repairs_only_the_failed_segment(malformed: bool) -> None:
    class Vision(Scripted):
        calls: list[str]

        def describe(
            self,
            call: Any,
            frame_uris: list[str],
            transcript: str,
            hints: dict[str, Any],
            *,
            instructions: str,
        ) -> Any:
            self.calls.append(hints["seg_id"])
            if self.calls == ["s1", "s2"]:
                if malformed:
                    raise InvalidResponse("label is required", "{}")
                raise ProviderError("provider timed out", retryable=True)
            if malformed and hints["seg_id"] == "s2":
                assert "label is required" in instructions and "Previous response" in instructions
            return fresh_segment().model_copy(update={"seg_id": hints["seg_id"]})

    bundle = Vision(script=good_script(clip()), plan=good_plan(clip()))
    bundle.calls = []
    pre = clip()
    pre.segments.append(pre.segments[0].model_copy(update={"seg_id": "s2", "start": 4, "end": 8}))
    result = vlm_context(initial_state(REF, pre), _runtime(bundle))
    assert len(result["seg_contexts"]) == 2
    assert bundle.calls == ["s1", "s2", "s2"]


@pytest.mark.parametrize("text", [None, 42, {"wrong": "shape"}])
def test_malformed_content_blocks_are_repairable(text: Any) -> None:
    response = httpx.Response(200, json={"choices": [{"message": {"content": [{"text": text}]}}]})
    with pytest.raises(InvalidResponse, match="string text"):
        _parse(response, type(good_script(clip())))


def test_timing_patch_can_change_source_span_but_cannot_escape_its_scene() -> None:
    plan = good_plan(clip(), seconds=1)
    issue = Issue(where="b1", span=(0, 4), problem="Too little picture", source="check")
    attempt = Attempt(n=1, draft=plan.model_dump(), issues=[issue], score=0)
    patch = PlanPatch.model_validate({"entries": [{"seg_id": "s1", "action": "keep", "src": [0, 3]}]})
    result = run_node(
        VIDEO_EDITOR_NODE,
        _state(script=good_script(clip()), attempts_log={"video_editor": [attempt]}),
        _runtime(_Recorder(patch)),
    )
    assert isinstance(result, EditPlan)
    assert result.entries[0].src == (0, 3)
    plan.entries[0] = plan.entries[0].model_copy(update={"src": (0, 5)})
    checked = edl_valid(plan, [fresh_segment()], 10, clip().segments)
    assert not checked.passed and "outside its scene" in checked.message
