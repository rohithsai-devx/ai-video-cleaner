"""Pure playback-builder checks for effects and gains that must respect holds."""

import pytest

from app.contracts import editdoc as e
from app.edits.playback import build_playback


def test_blur_extends_through_hold_when_reaching_source_endpoint() -> None:
    """A blur that reaches a clip's source endpoint stays on during freeze/narration hold.

    A blur that ends early keeps its normal source-to-output mapping.
    """
    rect = e.Rect(x=0.1, y=0.1, w=0.2, h=0.2)

    # --- freeze hold: endpoint-covering blur vs. early-ending blur ---
    freeze_clip = e.Clip(id="c1", src=(0.0, 4.0), speed=1.0, freeze_s=1.0)
    freeze_doc = e.EditDocView(
        clips=[freeze_clip],
        effects=e.Effects(
            blurs=[
                e.Blur(id="b_end", src=(2.0, 4.0), rect=rect),
                e.Blur(id="b_early", src=(1.0, 3.0), rect=rect),
            ]
        ),
        voice=e.VoiceSettings(mode="none"),
    )
    freeze_plan = build_playback(freeze_doc, mezz_url="x")
    freeze_unit = freeze_plan.units[0]
    freeze_by_id = {blur.id: blur for blur in freeze_plan.effects.blurs}

    assert freeze_unit.out_end == 5.0
    assert freeze_by_id["b_end"].out_end == freeze_unit.out_end
    assert freeze_by_id["b_early"].out_end == 3.0

    # --- narration hold: endpoint-covering blur outlasts the moving portion ---
    narr_clip = e.Clip(id="c2", src=(0.0, 2.0))
    narr_line = e.LineView(
        id="l1",
        clip_id="c2",
        offset=0.0,
        text="one two three four five six seven eight",
    )
    narr_doc = e.EditDocView(
        clips=[narr_clip],
        lines=[narr_line],
        voice=e.VoiceSettings(mode="ai"),
        effects=e.Effects(blurs=[e.Blur(id="b_narr", src=(0.0, 2.0), rect=rect)]),
    )
    narr_plan = build_playback(narr_doc, mezz_url="x")
    narr_unit = narr_plan.units[0]
    narr_blur = narr_plan.effects.blurs[0]

    assert narr_unit.hold_s > 0.0
    assert narr_unit.out_end > 2.0
    assert narr_blur.out_end == narr_unit.out_end


def test_ai_narration_gain_is_bounded_and_shared_with_export() -> None:
    doc = e.EditDocView(
        clips=[e.Clip(id="c1", src=(0, 10))],
        lines=[
            e.LineView(
                id="l1",
                clip_id="c1",
                offset=0,
                text="ready",
                audio=e.LineAudio(status="ready", dur=1, url="speech.wav", loudness_lufs=-20),
            ),
            e.LineView(
                id="l2",
                clip_id="c1",
                offset=1,
                text="legacy",
                audio=e.LineAudio(status="ready", dur=1, url="legacy.wav"),
            ),
        ],
        audio=e.AudioSettings(narration_gain_db=-6, normalize=True),
    )
    plan = build_playback(doc, mezz_url="x", loudness_lufs=-30)
    assert plan.lines[0].gain == pytest.approx(10 ** (6 / 20))
    assert plan.lines[1].gain == 1  # old ready clips use the same neutral fallback in both consumers
    assert plan.audio.narration_gain == pytest.approx(10 ** (-6 / 20))
    assert plan.audio.source_gain == pytest.approx(10 ** (12 / 20))

    loud = doc.model_copy(deep=True)
    assert loud.lines[0].audio is not None
    loud.lines[0].audio.loudness_lufs = 0
    assert build_playback(loud, mezz_url="x").lines[0].gain == pytest.approx(10 ** (-12 / 20))


def test_narration_correction_only_applies_to_normalized_ai_audio() -> None:
    audio = e.LineAudio(status="ready", dur=1, url="speech.wav", loudness_lufs=-20)
    cases: list[tuple[e.VoiceMode, bool]] = [("ai", False), ("original", True), ("none", True)]
    for mode, normalize in cases:
        doc = e.EditDocView(
            clips=[e.Clip(id="c1", src=(0, 2))],
            lines=[e.LineView(id="l1", clip_id="c1", offset=0, text="line", audio=audio)],
            voice=e.VoiceSettings(mode=mode),
            audio=e.AudioSettings(normalize=normalize),
        )
        assert build_playback(doc, mezz_url="x").lines[0].gain == 1
