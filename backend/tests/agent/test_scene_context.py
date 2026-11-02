"""Every consumer after context receives time-aligned scenes."""

import json
from typing import Any

from app.agent.agent import initial_state
from app.agent.prompts import SCRIPT_WRITER_AI, SCRIPT_WRITER_ORIGINAL
from app.agent.state import Decision
from app.contracts.pipeline import Drop, Step, TranscriptContext
from app.runs.packet import TRUST_ORDER
from tests.agent.test_graph import REF, Scripted, _run, clip, fresh_segment, good_plan, good_script

_SCENE_HEAD = "SCENE 1 · 0:00–0:04"
_SAID = 'SAID (speaker, highest authority): "beta quartz"'


class Recording(Scripted):
    """Also records what the reviewer's yes/no call is shown."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.verdicts: list[tuple[str, str]] = []

    def yes_no(self, call: Any, question: str, ctx: str) -> Decision:
        self.verdicts.append((question, ctx))
        return super().yes_no(call, question, ctx)


def _transcript() -> TranscriptContext:
    return TranscriptContext(
        steps=[Step(step_id="st1", title="Landing page", summary="opens the page", span=(0.0, 4.0))],
        key_terms=["quartz"],
        drops=[Drop(span=(0.2, 0.4), kind="filler", reason="um")],
    )


def _bodies(bundle: Scripted, schema: str) -> list[list[Any]]:
    return [m for m, name in zip(bundle.messages, bundle.schemas, strict=True) if name == schema]


def _scenes_of(messages: list[Any]) -> str:
    return json.loads(messages[1]["content"])["scenes"]


def test_writer_editor_reviewer_and_spot_writer_send_the_scene_packet() -> None:
    pre = clip()
    seg = fresh_segment().model_copy(update={"actions": ["clicks Export"], "headings": ["Reports"]})
    bundle = Recording(
        script=good_script(pre, text="beta quartz"),
        plan=good_plan(pre),
        p_yes={"script_writer": 0.1, "video_editor": 0.1},
        seg=seg,
        transcripts=[_transcript()],
        spot_ideas=[],
    )
    _run(bundle, initial_state(REF, pre, voice="ai"))

    writer = _scenes_of(_bodies(bundle, "Script")[0])
    assert writer.startswith(_SCENE_HEAD + ' · step "Landing page"')
    assert _SAID in writer and 'removed as filler: "alpha"' in writer
    assert "DID (from the screen): clicks Export" in writer and "ON SCREEN: Reports" in writer
    assert "transcript" not in json.loads(_bodies(bundle, "Script")[0][1]["content"])

    # The editor gets when, what was said and done, and the limits, not the screen text.
    editor = _scenes_of(_bodies(bundle, "EditPlan")[0])
    assert (
        _SAID in editor and "DID (from the screen): clicks Export" in editor and "LIMITS: picture" in editor
    )
    assert "ON SCREEN" not in editor

    # Both reviewer calls (yes/no and the critique) judge against the same scenes.
    assert bundle.verdicts
    assert all(_SAID in json.loads(ctx.split("\n\n", 1)[1])["scenes"] for _q, ctx in bundle.verdicts)
    assert all(TRUST_ORDER in question for question, _ctx in bundle.verdicts)

    spots = _bodies(bundle, "SpotIdeas")
    assert spots and _SAID in _scenes_of(spots[0])


def test_writer_system_prompt_differs_by_voice_and_forbids_summary_speak_and_padding() -> None:
    assert SCRIPT_WRITER_AI != SCRIPT_WRITER_ORIGINAL
    for prompt in (SCRIPT_WRITER_AI, SCRIPT_WRITER_ORIGINAL):
        assert '"Introduces..."' in prompt and '"Comments\n  that..."' in prompt
        assert "Never repeat a phrase or a sentence, and never add filler to reach a length." in prompt
        assert TRUST_ORDER in prompt
    assert "AI voice" in SCRIPT_WRITER_AI and "whole video" in SCRIPT_WRITER_AI
    assert "Add, remove or reword nothing" in SCRIPT_WRITER_ORIGINAL

    systems: dict[str, str] = {}
    for voice in ("ai", "original"):
        pre = clip()
        bundle = Scripted(script=good_script(pre), plan=good_plan(pre), p_yes=0.9)
        _run(bundle, initial_state(REF, pre, voice=voice))  # type: ignore[arg-type]
        systems[voice] = _bodies(bundle, "Script")[0][0]["content"]
    assert systems["ai"] == SCRIPT_WRITER_AI.format(voice_wps=2.0)
    assert systems["original"] == SCRIPT_WRITER_ORIGINAL.format(voice_wps=2.0)
