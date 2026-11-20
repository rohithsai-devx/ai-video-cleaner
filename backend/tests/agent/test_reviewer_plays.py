"""The reviewer judges what will actually play: `plays` rows in the edit stage (D5, C3)."""

import json

from app.agent.nodes.orchestrator import _summary
from app.agent.prompts import REVIEWER
from app.runs.packet import packet_for
from tests.agent.test_spot_validation import FITTING, _state


def test_c3_edit_stage_request_carries_plays_with_line_clip_picture_and_hold() -> None:
    # 12 s measured over the 9.8 s scene: slowed to 0.85x is 11.53 s of picture, then a 0.47 s hold.
    state = _state(stage="edit", clip_seconds={"b1": 12.0})
    draft = json.loads(_summary(state, packet_for(state)))
    (row,) = draft["plays"]
    assert row["block_id"] == "b1"
    assert row["line"] == FITTING
    assert row["scene"] == "the export dialog"
    assert (row["clip_s"], row["picture_s"], row["hold_s"]) == (12.0, 11.53, 0.47)


def test_script_stage_and_original_voice_have_no_plays() -> None:
    assert "plays" not in json.loads(_summary(_state(stage="script"), []))
    original = _state(stage="edit", voice="original")
    assert "plays" not in json.loads(_summary(original, packet_for(original)))


def test_reviewer_prompt_asks_each_line_to_match_its_picture() -> None:
    assert "Each line must describe the picture it plays over (see `plays`)." in REVIEWER
