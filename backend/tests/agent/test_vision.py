"""Vision tools stay inside the documented limits. No model and no network."""

import pytest

from app.agent.seed import draft_prompt, seed_doc
from app.agent.vision import VisionDeps, vision_tools
from app.contracts.preferences import CleanupPrefs, Preferences


def _tools() -> dict[str, object]:
    deps = VisionDeps(
        sample=lambda start, end, fps: [f"{start:.1f}-{fps}"],
        filmstrip=lambda start, end, count: f"{count} tiles",
        save_note=lambda start, end, answer: None,
    )
    return {tool.name: tool for tool in vision_tools(deps)}


def test_filmstrip_refuses_more_than_sixteen_tiles() -> None:
    filmstrip = _tools()["filmstrip"]
    with pytest.raises(ValueError, match="16"):
        filmstrip.func(src=[0, 4], count=17)  # type: ignore[attr-defined]


def test_sample_refuses_a_rate_above_four_fps() -> None:
    sample = _tools()["sample_frames"]
    with pytest.raises(ValueError, match="4"):
        sample.func(src=[0, 2], fps=5)  # type: ignore[attr-defined]
    assert sample.func(src=[1, 3], fps=2) == ["1.0-2"]  # type: ignore[attr-defined]


def test_first_draft_prompt_names_the_cleanup_flags() -> None:
    cleanup = CleanupPrefs(pauses=True, filler=False, retakes=False, slow_parts=False)
    text = draft_prompt("a product tour", cleanup)
    assert text.startswith("Make the first draft")
    assert "product tour" in text and "pauses" in text and "filler" not in text
    doc = seed_doc(Preferences(), [("s1", 0, 1.5), ("still", 2, 2)])
    assert [clip.id for clip in doc.clips] == ["s1"]
    assert doc.voice.mode == "original"
