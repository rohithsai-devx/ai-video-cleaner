"""T4: the review preview and the render plan the same units for one proposal."""

from typing import Any

import pytest

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import Segment
from app.runs import review

from .test_media import _RUN, _Clips, _engines, _Mem, _quiet_render, _two_blocks


def _shape(units: list[Any]) -> list[tuple[Any, ...]]:
    return [
        (u.audio, u.block_id, [(p.src, p.speed, p.freeze_s) for p in u.pieces], round(u.seconds, 6))
        for u in units
    ]


@pytest.mark.parametrize("voice", ["ai", "original"])
async def test_t4_preview_and_render_plan_identical_units(
    monkeypatch: pytest.MonkeyPatch, voice: VoiceMode
) -> None:
    seen: dict[str, Any] = {}
    _quiet_render(monkeypatch, seen)  # probe reports 100 fps
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    lengths = {"alpha": (b"wav-alpha", 0.4), "beta": (b"wav-beta", 1.25)}
    proposal = _two_blocks()
    segments = [
        Segment(seg_id=e.seg_id, start=e.src[0], end=e.src[1], frame_ids=[], active=True)
        for e in proposal.edit_plan.entries
    ]
    uri = storage.output_uri(_RUN.id, proposal.version)
    await _engines(storage, _Clips(lengths)).render(_RUN, proposal, uri, voice=voice, segments=segments)

    clip_seconds = {"b1": 0.4, "b2": 1.25} if voice == "ai" else {}
    preview = review.preview_units(
        proposal, voice=voice, fps=100, segments=segments, clip_seconds=clip_seconds
    )

    assert seen["units"]
    assert _shape(preview) == _shape(seen["units"])
