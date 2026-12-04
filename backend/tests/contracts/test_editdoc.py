"""EditDoc, ops and preferences: the per-field half of the mechanical validation (design §7, §9, §13)."""

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from app.chats.schemas import ChatEvent, MessageCreate
from app.contracts.editdoc import EditDoc, EditDocView, Op
from app.contracts.preferences import Preferences
from app.edits.schemas import DraftPatch

DOC: dict[str, Any] = {
    "schema": 1,
    "clips": [{"id": "c1", "src": [10.0, 15.0], "speed": 1.0, "freeze_s": 0.0, "label": "New tab"}],
    "lines": [{"id": "l1", "clip_id": "c1", "offset": 0.4, "text": "Here's how to set up your workspace."}],
    "voice": {"mode": "ai", "voice_id": "coral"},
    "captions": {"enabled": True, "style": "box", "position": "bottom"},
    "audio": {"source_gain_db": 0.0, "narration_gain_db": -3.0, "normalize": True},
    "effects": {
        "zooms": [{"id": "z1", "src": [41.2, 44.8], "x": 0.83, "y": 0.14, "scale": 2.5, "ease_s": 0.4}],
        "blurs": [
            {
                "id": "b1",
                "src": [12.0, 14.0],
                "rect": {"x": 0.6, "y": 0.05, "w": 0.3, "h": 0.06},
                "strength": 0.6,
            }
        ],
        "crop": {"x": 0.0, "y": 0.08, "w": 1.0, "h": 0.92},
        "cursor": {"highlight": True, "smooth": True},
        "background": {"enabled": False, "fill": "#1b1e24", "padding": 0.06, "radius": 12},
        "title_cards": [{"id": "t1", "at": "start", "text": "Workspace setup", "dur": 2.0}],
    },
}
OPS = TypeAdapter(list[Op])


def test_design_doc_example_round_trips_with_the_schema_key() -> None:
    doc = EditDoc.model_validate(DOC)
    assert doc.schema_version == 1
    assert doc.model_dump(mode="json", by_alias=True) == DOC


def test_minimal_doc_fills_defaults() -> None:
    doc = EditDoc.model_validate({"clips": []})
    assert doc.voice.mode == "ai" and doc.captions.enabled and doc.effects.zooms == []


def test_view_lines_carry_audio() -> None:
    view = EditDocView.model_validate(
        {**DOC, "lines": [{**DOC["lines"][0], "audio": {"status": "pending", "dur": None}}]}
    )
    assert view.lines[0].audio is not None and view.lines[0].audio.status == "pending"


@pytest.mark.parametrize(
    "bad",
    [
        {"src": [15.0, 10.0]},
        {"src": [-1.0, 2.0]},
        {"speed": 4.5},
        {"speed": 0.25},
        {"freeze_s": 6},
    ],
)
def test_clip_fields_are_bounded(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        EditDoc.model_validate({**DOC, "clips": [{**DOC["clips"][0], **bad}]})


def test_every_design_op_parses_by_its_op_name() -> None:
    ops = OPS.validate_python(
        [
            {"op": "clip.trim", "clip_id": "c1", "start": 18.0, "end": None},
            {"op": "clip.split", "clip_id": "c3", "at": 60.5},
            {"op": "clip.delete", "clip_id": "c5"},
            {"op": "clip.move", "clip_id": "c4", "index": 1},
            {"op": "clip.add", "src": [70.0, 80.0], "index": 3},
            {"op": "clip.speed", "clip_id": "c2", "speed": 1.5, "freeze_s": 0.0},
            {"op": "line.set", "line_id": "l3", "text": "x"},
            {"op": "line.add", "clip_id": "c2", "offset": 1.0, "text": "x"},
            {"op": "line.move", "line_id": "l3", "clip_id": "c2", "offset": 0.0},
            {"op": "line.delete", "line_id": "l4"},
            {"op": "voice.set", "mode": "ai", "voice_id": "coral"},
            {"op": "captions.set", "enabled": True, "style": "bold"},
            {"op": "zoom.upsert", "id": "z1", "src": [41.2, 44.8], "x": 0.83, "y": 0.14, "scale": 2.5},
            {"op": "zoom.delete", "id": "z1"},
            {
                "op": "style.set",
                "cursor": {"highlight": True},
                "background": {"enabled": True, "padding": 0.05},
            },
            {"op": "title.upsert", "id": "t1", "at": "start", "text": "Intro", "dur": 2.0},
            {"op": "title.delete", "id": "t1"},
            {"op": "clip.rename", "clip_id": "c1", "label": "Open settings"},
            {"op": "audio.set", "narration_gain_db": -3},
            {
                "op": "blur.upsert",
                "temp_id": "tmp_b",
                "src": [1, 2],
                "rect": {"x": 0, "y": 0, "w": 0.2, "h": 0.1},
            },
            {"op": "blur.delete", "id": "b1"},
            {"op": "crop.set", "rect": {"x": 0, "y": 0.1, "w": 1, "h": 0.9}},
            {"op": "crop.set", "rect": None},
        ]
    )
    assert [type(o).__name__ for o in ops][:3] == ["ClipTrim", "ClipSplit", "ClipDelete"]
    assert len(ops) == 23


@pytest.mark.parametrize(
    "bad",
    [
        {"op": "clip.explode", "clip_id": "c1"},
        {"op": "clip.speed", "clip_id": "c1", "speed": 5},
        {"op": "clip.speed", "clip_id": "c1", "speed": 1, "freeze_s": 6},
        {"op": "zoom.upsert", "src": [1, 2], "x": 1.2, "y": 0.5, "scale": 2},
        {"op": "zoom.upsert", "src": [1, 2], "x": 0.5, "y": 0.5, "scale": 0.9},
        {"op": "title.upsert", "at": "start", "text": "x", "dur": 7},
        {"op": "line.set", "line_id": "l1", "text": "x" * 501},
        {"op": "style.set", "background": {"fill": "red"}},
        {"op": "clip.rename", "clip_id": "c1", "label": "x" * 81},
        {"op": "clip.delete", "clip_id": "c1", "prefer": "file"},  # unknown keys are refused
        {"op": "voice.set", "mode": "ai", "voice_id": "nova"},  # not in the catalog
        {"op": "zoom.upsert", "src": [1, 2], "x": 0.5, "y": 0.5, "scale": 2, "ease_s": 2},
        {"op": "blur.upsert", "src": [1, 2], "rect": {"x": 0.9, "y": 0, "w": 0.2, "h": 0.1}},  # off-frame
        {"op": "blur.upsert", "src": [1, 2], "rect": {"x": 0, "y": 0, "w": 0.2, "h": 0.1}, "strength": 0},
        {"op": "crop.set", "rect": {"x": 0, "y": 0, "w": 0.1, "h": 1}},  # under a fifth of the frame
        {"op": "audio.set", "source_gain_db": 30},
        {"op": "line.add", "clip_id": "c1", "offset": 0, "text": "x", "temp_id": "new 1"},
    ],
)
def test_ops_reject_out_of_range_fields(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        OPS.validate_python([bad])


def test_unknown_doc_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        EditDoc.model_validate({**DOC, "transitions": []})
    with pytest.raises(ValidationError):
        EditDoc.model_validate({**DOC, "clips": [{**DOC["clips"][0], "transition_in": {"type": "fade"}}]})


def test_patch_dry_run_defaults_off() -> None:
    patch = DraftPatch.model_validate({"base_rev": 3, "ops": [{"op": "clip.delete", "clip_id": "c1"}]})
    assert patch.dry_run is False


def test_patch_needs_at_least_one_op() -> None:
    with pytest.raises(ValidationError):
        DraftPatch.model_validate({"base_rev": 1, "ops": []})


def test_preferences_default_when_empty() -> None:
    prefs = Preferences.model_validate({})
    assert prefs.voice.mode == "ai" and prefs.cleanup.filler and not prefs.style.background


def test_mentions_and_chat_events_are_discriminated() -> None:
    msg = MessageCreate.model_validate(
        {
            "text": "shorter",
            "mentions": [
                {"kind": "clip", "id": "c1"},
                {"kind": "range", "src": [1, 2]},
                {"kind": "title", "id": "t1"},
            ],
            "view": {"playhead_out_t": 4.2, "selection": {"range": [3, 6]}},
        }
    )
    assert [m.kind for m in msg.mentions] == ["clip", "range", "title"]
    assert msg.view is not None and type(msg.view.selection).__name__ == "RangeSelection"
    with pytest.raises(ValidationError):
        MessageCreate.model_validate(
            {"text": "x", "view": {"playhead_out_t": 1, "selection": {"range": [5, 2]}}}
        )
    focus = TypeAdapter(ChatEvent).validate_python(
        {
            "seq": 7,
            "chat_id": "ch",
            "at": "2026-12-04T10:00:00Z",
            "type": "ui_focus",
            "data": {"out_t": 12.5, "selection": {"kind": "clip", "ids": ["c3"]}, "label": "Clip 3"},
        }
    )
    assert type(focus).__name__ == "UiFocusEvent"
    event = TypeAdapter(ChatEvent).validate_python(
        {
            "seq": None,
            "chat_id": "ch",
            "at": "2026-12-04T10:00:00Z",
            "type": "phase",
            "data": {"phase": "thinking"},
        }
    )
    assert type(event).__name__ == "PhaseEvent"
    with pytest.raises(ValidationError):
        TypeAdapter(ChatEvent).validate_python(
            {
                "seq": 1,
                "chat_id": "ch",
                "at": "2026-12-04T10:00:00Z",
                "type": "phase",
                "data": {"phase": "nap"},
            }
        )
