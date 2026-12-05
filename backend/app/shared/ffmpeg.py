"""Bounded FFmpeg subprocesses and input metadata used by media workers."""

import asyncio
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class MediaError(RuntimeError):
    """Probe or encode failed for the uploaded recording."""


@dataclass(frozen=True)
class Probe:
    duration: float
    fps: float
    rate: str
    width: int
    height: int
    has_audio: bool
    codec: str = ""


async def probe(path: Path) -> Probe:
    raw = await _exec(
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    )
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MediaError("ffprobe returned invalid metadata") from exc
    streams = data.get("streams") or []
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    if video is None:
        raise MediaError("the file has no video stream")
    fps, rate = _rate(video)
    return Probe(
        duration=await _duration(path, data, video),
        fps=fps,
        rate=rate,
        width=int(video["width"]),
        height=int(video["height"]),
        has_audio=any(stream.get("codec_type") == "audio" for stream in streams),
        codec=str(video.get("codec_name") or ""),
    )


async def _ffmpeg(*args: str, cwd: Path | None = None) -> None:
    await _exec("ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error", *args, cwd=cwd)


async def _exec(*args: str, cwd: Path | None = None) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(360):
            stdout, stderr = await proc.communicate()
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()
        raise
    if proc.returncode != 0:
        detail = (stderr or stdout).decode(errors="replace")[-2000:]
        raise MediaError(f"{args[0]} exited {proc.returncode}: {detail}")
    return stdout


async def _duration(path: Path, data: dict[str, Any], video: dict[str, Any]) -> float:
    candidates = ((data.get("format") or {}).get("duration"), video.get("duration"))
    for raw in candidates:
        if raw is None:
            continue
        try:
            duration = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(duration) and duration > 0:
            return duration
    # MediaRecorder webm has no duration element: read the last video packet's timestamp.
    packets = await _exec(
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "packet=pts_time",
        "-of",
        "csv=p=0",
        str(path),
    )
    for line in reversed(packets.decode().splitlines()):
        try:
            seconds = float(line.strip())
        except ValueError:
            continue
        if seconds > 0:
            return seconds
    raise MediaError("ffprobe returned no duration")


def _rate(video: dict[str, Any]) -> tuple[float, str]:
    for key in ("r_frame_rate", "avg_frame_rate"):
        raw = str(video.get(key) or "")
        if "/" not in raw:
            continue
        num, den = raw.split("/", 1)
        if float(den) == 0:
            continue
        fps = float(num) / float(den)
        if fps > 0:
            return fps, raw
    raise MediaError("video stream has no frame rate")
