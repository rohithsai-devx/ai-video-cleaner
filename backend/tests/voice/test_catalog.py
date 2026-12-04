"""The voice catalog: ids match the EditDoc enum; wps is measured from the samples, not typed in."""

import pytest


def test_catalog_matches_the_editdoc_voice_enum() -> None:
    from typing import get_args

    from app.contracts.editdoc import VoiceId
    from app.shared.config import VOICES

    assert sorted(get_args(VoiceId)) == sorted(v["id"] for v in VOICES)


def test_words_per_second_ignores_edge_silence() -> None:
    import subprocess
    from shutil import which

    if which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    from scripts.make_voice_samples import speech_seconds

    # 0.5 s silence, 2 s tone, 1 s silence
    wav = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=if(between(t\\,0.5\\,2.5)\\,0.5*sin(2*PI*440*t)\\,0):s=16000:d=3.5",
            "-f",
            "wav",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    ).stdout
    assert speech_seconds(wav) == pytest.approx(2.0, abs=0.05)
