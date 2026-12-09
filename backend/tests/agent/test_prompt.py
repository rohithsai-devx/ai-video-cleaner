"""The model sees mentions and a playhead mapped onto the draft."""

from app.agent.prompt import render_user_turn
from app.agent.turn_gate import TurnGate
from app.chats.schemas import ChatView, ItemMention, RangeMention
from app.contracts.editdoc import Clip, EditDocView
from app.edits.playback import build_playback


def test_user_turn_maps_the_playhead_and_names_mentions() -> None:
    doc = EditDocView(clips=[Clip(id="c1", src=(10, 14), speed=2)])
    plan = build_playback(doc, mezz_url="")
    text = render_user_turn(
        "Cut this",
        [ItemMention(kind="clip", id="c1"), RangeMention(kind="range", src=(10, 12))],
        ChatView(playhead_out_t=1, panel="script"),
        plan,
    )
    assert "clip c1" in text
    assert "source range 10.000–12.000s" in text
    assert "source 12.000s on clip c1" in text
    assert "panel script" in text


def test_turn_gate_ends_when_stopped_and_injects_a_steer() -> None:
    stopped = TurnGate(lambda: True, lambda: False, lambda: [])
    assert stopped.before_model(None, None)["jump_to"] == "end"  # type: ignore[index]
    steered = TurnGate(lambda: False, lambda: False, lambda: ["Also cut the pause."])
    update = steered.before_model(None, None)
    assert update is not None
    assert update["messages"][0].content == "Also cut the pause."  # type: ignore[index]
    capped = TurnGate(lambda: False, lambda: True, lambda: [])
    assert "cost limit" in capped.before_model(None, None)["messages"][0].content  # type: ignore[index]
