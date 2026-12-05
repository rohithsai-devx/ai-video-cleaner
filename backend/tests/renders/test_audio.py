from pathlib import Path

from app.contracts.editdoc import PlaybackLine
from app.renders.encode import _narration


def test_export_uses_plan_line_gain_and_user_narration_gain() -> None:
    chains: list[str] = []
    args: list[str] = []
    lines = [PlaybackLine(line_id="l1", out_start=2, audio_url="speech", gain=2)]
    result = _narration(chains, args, lines, {"speech": Path("speech.wav")}, 0.5, 1)
    assert "volume=2.000000000" in chains[0]
    assert result.endswith("volume=0.500000000")
    assert args == ["-i", "speech.wav"]
