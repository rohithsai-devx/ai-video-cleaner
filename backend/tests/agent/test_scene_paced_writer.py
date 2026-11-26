"""Lane A of scene-paced narration: one scene per block, spoken at the script stage."""

import json
from typing import Any

import pytest

from app.agent.nodes.orchestrator import _results, _route_target
from app.agent.nodes.script_writer import script_writer
from app.agent.nodes.video_editor import video_editor
from app.contracts.pipeline import Script, ScriptBlock
from app.runs import checks
from app.runs.packet import Scene, SceneLimits, SceneScreen, packet_for
from app.shared.config import get_settings
from tests.agent.test_graph import Scripted, clip, fresh_segment, good_plan, good_script
from tests.agent.test_revise import _runtime, _state


@pytest.fixture(autouse=True)
def _anchored_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests cover the anchored path; it is off by default (config.anchored_narration)."""
    from app.shared.config import get_settings

    monkeypatch.setattr(get_settings(), "anchored_narration", True)


def _scene(
    seg_id: str,
    at: tuple[float, float],
    narration: tuple[float, float],
    *,
    idle: bool = False,
    heading: str = "",
) -> Scene:
    return Scene(
        seg_id=seg_id,
        at=at,
        step=None,
        speech=None,
        screen=SceneScreen(headings=[heading] if heading else []),
        limits=SceneLimits(plays=at, narration=narration, idle=idle),
    )


def _block(block_id: str, seg_ids: list[str], text: str, span: tuple[float, float]) -> ScriptBlock:
    return ScriptBlock(
        block_id=block_id,
        text=text,
        seg_ids=seg_ids,
        source_span=span,
        target_min=0.0,
        target_max=span[1] - span[0],
        est_dur=len(text.split()) / 2.0,
    )


def _two_blocks(second: str = "gamma delta") -> Script:
    return Script(
        blocks=[
            _block("b1", ["s1"], "alpha beta", (0.0, 2.0)),
            _block("b2", ["s1"], second, (2.0, 4.0)),
        ]
    )


class _Speaker:
    def __init__(self, seconds: float = 3.25) -> None:
        self.seconds = seconds
        self.calls: list[str] = []

    def __call__(self, text: str) -> float:
        self.calls.append(text)
        return self.seconds


# A1
def test_a_block_over_two_speakable_scenes_fails_and_names_the_second() -> None:
    scenes = [
        _scene("s1", (0.0, 4.0), (2.0, 4.0), heading="Login"),
        _scene("s2", (4.0, 8.0), (2.5, 4.0), heading="Billing"),
    ]
    script = Script(blocks=[_block("b1", ["s1", "s2"], "one two three", (0.0, 8.0))])
    result = checks.one_scene_per_block(script, scenes)
    assert not result.passed
    assert result.target == "script_writer"
    assert _route_target(result) == "script_writer"
    assert "Billing" in result.issues[0].problem
    assert "one_scene_per_block" in checks._CHECK_NAMES


def test_an_idle_or_short_scene_may_join_a_neighbour() -> None:
    scenes = [
        _scene("s1", (0.0, 4.0), (2.0, 4.0)),
        _scene("s2", (4.0, 6.0), (2.0, 2.0), idle=True),
        _scene("s3", (6.0, 7.0), (0.5, 2.4)),
    ]
    script = Script(blocks=[_block("b1", ["s1", "s2", "s3"], "one two three", (0.0, 7.0))])
    assert checks.one_scene_per_block(script, scenes).passed
    assert checks.MIN_LINE_S == 2.5


# A2
def test_the_script_stage_does_not_judge_measured_seconds() -> None:
    pre = clip()
    speaker = _Speaker(seconds=30.0)  # the word estimate for "alpha beta" is 1 s
    state = _state(seg_contexts=[fresh_segment()])
    bundle = Scripted(script=good_script(pre), plan=good_plan(pre))
    out = script_writer(state, _runtime(bundle, speak=speaker))
    assert out["clip_seconds"] == {"b1": 30.0}
    reviewed = state.model_copy(update=out)
    results = {r.name: r for r in _results(reviewed, packet_for(reviewed))}
    # The script stage runs only script checks; the measured clip is judged against the fitted
    # picture at the edit stage (hold_bounded, dead_air), not by a length band.
    assert set(results) == {r.name for r in checks.script_checks(reviewed, packet_for(reviewed))}
    # anchored narration (on by default) puts lines on moments instead of one scene per block
    assert "one_scene_per_block" not in results and "length_fit" not in results


def test_with_anchored_narration_off_the_script_stage_runs_one_scene_per_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "anchored_narration", False)
    state = _state(script=_two_blocks(), seg_contexts=[fresh_segment()])
    results = {r.name for r in checks.script_checks(state, packet_for(state))}
    assert "one_scene_per_block" in results and "one_scene_per_block" in checks.SOFT_CHECKS


# A3
def test_a_patched_block_is_the_only_one_spoken_again() -> None:
    pre = clip()
    speaker = _Speaker()
    state = _state(script=_two_blocks(), clip_seconds={"b1": 1.0, "b2": 1.0}, seg_contexts=[fresh_segment()])
    bundle = Scripted(script=_two_blocks("gamma delta epsilon"), plan=good_plan(pre))
    out = script_writer(state, _runtime(bundle, speak=speaker))
    assert speaker.calls == ["gamma delta epsilon"]
    assert out["clip_seconds"] == {"b1": 1.0, "b2": 3.25}


# A4
def test_the_editor_does_not_speak_and_still_sends_narration() -> None:
    pre = clip()

    def speak(_text: str) -> float:
        raise AssertionError("the editor must not speak")

    state = _state(script=good_script(pre), clip_seconds={"b1": 3.25}, seg_contexts=[fresh_segment()])
    bundle = Scripted(script=good_script(pre), plan=good_plan(pre))
    out: dict[str, Any] = video_editor(state, _runtime(bundle, speak=speak))
    assert "clip_seconds" not in out
    body = json.loads(bundle.messages[-1][1]["content"])
    assert body["narration_s"] == {"b1": 3.25}


# A5
def test_original_voice_makes_no_speaker_calls_and_skips_the_scene_check() -> None:
    pre = clip()

    def speak(_text: str) -> float:
        raise AssertionError("original voice must not be spoken")

    state = _state(voice="original", seg_contexts=[fresh_segment()])
    bundle = Scripted(script=good_script(pre), plan=good_plan(pre))
    out = script_writer(state, _runtime(bundle, speak=speak))
    assert "clip_seconds" not in out
    video_editor(state.model_copy(update=out), _runtime(bundle, speak=speak))
    scenes = [_scene("s1", (0.0, 4.0), (2.0, 4.0)), _scene("s2", (4.0, 8.0), (2.5, 4.0))]
    script = Script(blocks=[_block("b1", ["s1", "s2"], "one two three", (0.0, 8.0))])
    assert checks.one_scene_per_block(script, scenes, voice="original").passed
