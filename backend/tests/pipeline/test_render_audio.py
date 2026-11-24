"""Lane R: render audio is 48 kHz mono, loudness-normalised, and read from the mezzanine."""

import asyncio
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from app.pipeline import media
from app.pipeline.media import Probe
from app.runs.timeline import Piece, Unit

from .test_media import _RUN, _blocks, _engines, _Fails, _Mem, _tone

_NO_FFMPEG = shutil.which("ffmpeg") is None


def test_r1_graph_is_48k_and_loudnorm_then_aresample() -> None:
    units = [Unit([Piece((0.0, 1.0))], "source"), Unit([Piece((1.0, 2.0))], "clip", "b1")]
    graph = media._graph(units, {"source": 1, "b1": 2}, 30.0)
    assert "16000" not in graph
    assert "48000" in graph
    assert ("[aj]loudnorm=I=-16:TP=-1.5:LRA=11,alimiter=limit=0.708:level=false,aresample=48000[a]") in graph
    assert "[v][aj]" in graph


async def _run(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    out, _ = await proc.communicate()
    assert proc.returncode == 0, out.decode()
    return out.decode()


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
async def test_r2_quiet_tone_renders_near_minus_16_lufs(tmp_path: Path) -> None:
    src = tmp_path / "src.mp4"
    await _run(
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=10",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=10:sample_rate=48000",
        "-af", "volume=-30dB", "-ac", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(src),
    )  # fmt: skip
    # Calibrate: a sine at 0.1 amplitude is far below -16 LUFS before the pass.
    out = tmp_path / "out.mp4"
    await media._encode(src, {"source": src}, [Unit([Piece((0.0, 10.0))], "source")], out, 10.0)
    report = await _run("ffmpeg", "-nostats", "-i", str(out), "-af", "ebur128=peak=true", "-f", "null", "-")
    integrated = float(re.findall(r"I:\s+(-?\d+\.\d+) LUFS", report)[-1])
    assert integrated == pytest.approx(-16, abs=1.5)
    info = await _run(
        "ffprobe", "-v", "error", "-show_entries", "stream=sample_rate", "-of", "csv=p=0", str(out)
    )
    assert "48000" in info


# Pink noise with a 3 Hz syllable-like envelope: enough crest that single-pass loudnorm alone
# encodes at about -1.1 dBTP (the real renders reached -0.9..+0.3), so the limiter is what passes.
_SPEECHLIKE = (
    "anoisesrc=color=pink:amplitude=0.3:duration=10:sample_rate=48000:seed=42,"
    "volume='0.2+0.8*abs(sin(2*PI*3*t))':eval=frame"
)


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
async def test_r1_true_peak_stays_at_or_below_minus_1_dbtp(tmp_path: Path) -> None:
    wav = tmp_path / "speechlike.wav"
    await _run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", _SPEECHLIKE, "-ac", "1", str(wav))
    mezz = tmp_path / "mezz.mp4"
    await _run(
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=10",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mezz),
    )  # fmt: skip
    out = tmp_path / "out.mp4"
    await media._encode(mezz, {"source": wav}, [Unit([Piece((0.0, 10.0))], "source")], out, 10.0)
    report = await _run("ffmpeg", "-nostats", "-i", str(out), "-af", "ebur128=peak=true", "-f", "null", "-")
    integrated = float(re.findall(r"I:\s+(-?\d+\.\d+) LUFS", report)[-1])
    true_peak = float(re.findall(r"True peak:\s+Peak:\s+(-?\d+\.\d+) dBFS", report)[-1])
    assert integrated == pytest.approx(-16, abs=1.5)
    # The gate is -1 dBTP; keep 0.5 dB of margin for encoder variance.
    assert true_peak <= -1.5


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
async def test_r3_mezzanine_without_audio_falls_back_to_the_wav(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = tmp_path / "v.mp4"
    await _run(
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=4",
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
    )  # fmt: skip
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = video.read_bytes()
    storage.objects[storage.audio_uri(_RUN.id)] = _tone(4)
    seen: dict[str, Any] = {}

    async def encode(mezz: Path, audio: dict[str, Path], units: list[Any], out: Path, fps: float) -> None:
        del units, fps
        seen["audio"] = audio["source"].name
        seen["mezz"] = mezz.name
        await asyncio.to_thread(out.write_bytes, b"mp4")

    async def poster(_video: Path, dest: Path) -> None:
        await asyncio.to_thread(dest.write_bytes, b"\xff\xd8")

    monkeypatch.setattr(media, "_encode", encode)
    monkeypatch.setattr(media, "_poster", poster)
    proposal = _blocks(duration=4, cuttable=True, min_dur=0.3, est_dur=4)
    uri = storage.output_uri(_RUN.id, proposal.version)
    await _engines(storage, _Fails(times=0, retryable=False)).render(
        _RUN, proposal, uri, voice="original", segments=[]
    )
    assert seen["audio"] == "audio.wav"


def test_transcode_keeps_aac_audio_in_the_mezzanine(tmp_path: Path) -> None:
    if _NO_FFMPEG:
        pytest.skip("ffmpeg is not on PATH")

    async def go() -> Probe:
        src = tmp_path / "src.mp4"
        await _run(
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=2",
            "-f", "lavfi", "-i", "sine=duration=2:sample_rate=44100", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-c:a", "aac", str(src),
        )  # fmt: skip
        info = await media.probe(src)
        mezz, wav = tmp_path / "m.mp4", tmp_path / "a.wav"
        await media.transcode(src, mezz, wav, info)
        return await media.probe(mezz)

    mezz_info = asyncio.run(go())
    assert mezz_info.has_audio
