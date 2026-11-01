"""Live smoke for the STT wire: OpenAI TTS speaks a sentence, Whisper transcribes it.

Runs only with RUN_LIVE=1 (and an OpenAI key); costs a few cents. Not part of the normal suite.
"""

import os
from pathlib import Path

import pytest

from app.providers.bundle import Call, build
from app.shared.config import get_settings

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("RUN_LIVE"), reason="live smoke; set RUN_LIVE=1"),
    pytest.mark.skipif(
        not get_settings().openai_api_key.get_secret_value(), reason="needs OPENAI_API_KEY"
    ),
]


def test_tts_then_whisper_roundtrip(tmp_path: Path) -> None:
    settings = get_settings()
    if settings.transcribe_provider != "openai":
        pytest.skip(f"transcribe provider is {settings.transcribe_provider}, not openai")
    providers = build(settings)
    call = Call(workspace_id="live-smoke", run_id="live-smoke", stage="live_smoke")

    spoken = "Hello from Stepwise. This recording proves speech to text works."
    clip = providers.synthesize(call, spoken, "")
    speech = tmp_path / "speech.wav"
    speech.write_bytes(clip.audio)

    words = providers.transcribe(call, str(speech))

    assert len(words) >= 6, f"expected a real sentence, got {len(words)} words"
    starts = [w.start for w in words]
    assert starts == sorted(starts) and starts[0] >= 0.0, f"timestamps not monotonic: {starts}"
    assert words[-1].end <= clip.duration_s + 1.0, "word ends past the clip"
    text = " ".join(w.w.lower().strip(".,") for w in words)
    for expected in ("hello", "stepwise", "works"):
        assert expected in text, f"expected {expected!r} in transcript: {text}"