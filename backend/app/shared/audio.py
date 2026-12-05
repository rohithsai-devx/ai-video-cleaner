"""Shared asynchronous FFmpeg audio measurements."""

import re
from pathlib import Path

from app.shared.ffmpeg import _exec


async def measure_loudness(path: Path) -> float | None:
    report = await _exec(
        "ffmpeg", "-v", "error", "-i", str(path),
        "-af", "ebur128=metadata=1,ametadata=mode=print:key=lavfi.r128.I:file=-",
        "-f", "null", "-",
    )  # fmt: skip
    levels = re.findall(rb"lavfi\.r128\.I=(-?\d+\.\d+)", report)
    level = float(levels[-1]) if levels else -70.0
    return level if level > -70.0 else None
