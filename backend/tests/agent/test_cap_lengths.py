"""Lane L: a capped run that ships an earlier script attempt measures its lines from the clip store."""

from types import SimpleNamespace
from typing import Any, cast

from langgraph.runtime import Runtime

from app.agent.nodes.orchestrator import _redo
from app.agent.state import Ctx
from app.contracts.pipeline import Attempt, CheckResult, Script
from app.runs import checks
from tests.agent.test_graph import Scripted, clip, fresh_segment, good_plan, good_script
from tests.agent.test_revise import _state

FIRST = "alpha beta"  # attempt 1, the best one
LAST = "alpha beta quartz"  # attempt 2, the draft in state when the cap hits


class _ClipStore:
    """Content-addressed speaker: text already spoken returns its stored length, no synthesis."""

    def __init__(self, lengths: dict[str, float]) -> None:
        self.lengths = dict(lengths)
        self.synthesised: list[str] = []

    def __call__(self, text: str) -> float:
        if text not in self.lengths:
            self.synthesised.append(text)
            self.lengths[text] = 2.0
        return self.lengths[text]


def _capped(stage: str = "script") -> Any:
    pre = clip()
    first = good_script(pre, text=FIRST)
    last = good_script(pre, text=LAST)
    log = {
        "script_writer": [
            Attempt(n=1, draft=first.model_dump(mode="json"), issues=[], score=1.0),
        ]
    }
    return _state(
        stage=stage,
        script=last,
        edit_plan=good_plan(pre) if stage == "edit" else None,
        clip_seconds={"b1": 1.5},  # spoken for LAST
        seg_contexts=[fresh_segment()],
        attempts_log=log,
    )


def _fail() -> list[CheckResult]:
    return [CheckResult(name="length_fit", passed=False, target="script_writer")]


def _cap(state: Any, speak: Any) -> dict[str, Any]:
    pre = clip()
    bundle = Scripted(script=good_script(pre), plan=good_plan(pre))
    context = Ctx(bundle=bundle, workspace_id="ws", max_attempts=1, speak=speak)
    runtime = cast(Runtime[Ctx], SimpleNamespace(context=context))
    command = _redo(state, "script_writer", [], _fail(), None, runtime)
    update = command.update
    assert isinstance(update, dict)
    assert isinstance(update["script"], Script) and update["script"].blocks[0].text == FIRST
    return update


# L1
def test_the_cap_measures_the_shipped_attempt_from_the_clip_store() -> None:
    store = _ClipStore({FIRST: 30.0, LAST: 1.5})
    update = _cap(_capped(), store)
    assert update["clip_seconds"] == {"b1": 30.0}
    assert store.synthesised == []


# L2
def test_hold_bounded_sees_the_measured_length_of_the_shipped_attempt() -> None:
    store = _ClipStore({FIRST: 30.0, LAST: 1.5})
    update = _cap(_capped("edit"), store)
    holds = [r for r in update["checks"] if r.name == checks.HOLD_BOUNDED]
    assert holds and not all(r.passed for r in holds)

    # Without the measured length the same draft shows no hold.
    unmeasured = _cap(_capped("edit"), None)
    assert not [r for r in unmeasured["checks"] if r.name == checks.HOLD_BOUNDED and not r.passed]


# L3
def test_without_a_speaker_the_cap_keeps_matching_clips() -> None:
    state = _capped()
    update = _cap(state, None)
    expected = checks.matching_clips(state.script, update["script"], state.clip_seconds) or {}
    assert update["clip_seconds"] == expected == {}
