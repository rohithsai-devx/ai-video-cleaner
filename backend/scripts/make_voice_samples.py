"""Generate the static voice previews and measure each voice's speaking rate (words per second).

    uv run python scripts/make_voice_samples.py                # synthesize (OPENAI_API_KEY) and measure
    uv run python scripts/make_voice_samples.py --measure-only # re-measure the existing samples

Needs the ffmpeg CLI. The measured `wps` is written into app/shared/voices.json next to each voice, which
GET /voices returns and the playback plan uses to estimate a line's length before its audio exists.
"""

import json
import re
import subprocess
import sys
from pathlib import Path
from shutil import which

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.shared.config import VOICES, VOICES_FILE, get_settings

SAMPLE_TEXT = "Here's how to set up a new project in under a minute."
SAMPLES_DIR = Path(__file__).resolve().parents[2] / "frontend" / "public" / "voice-samples"
_TO_MP3 = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", "pipe:0"]
_TO_MP3 += ["-codec:a", "libmp3lame", "-q:a", "4", "-f", "mp3", "pipe:1"]
_START = re.compile(r"silence_start: (-?[\d.]+)")
_END = re.compile(r"silence_end: ([\d.]+)")
_TIME = re.compile(r"time=(\d+):(\d+):([\d.]+)")


def speech_seconds(audio: bytes) -> float:
    """Seconds from the first to the last sound, so leading and trailing silence do not slow the rate.
    Pauses inside the sentence count: they are part of how the voice reads."""
    out = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            "pipe:0",
            "-af",
            "silencedetect=noise=-40dB:d=0.15",
            "-f",
            "null",
            "-",
        ],
        input=audio,
        capture_output=True,
        check=True,
    ).stderr.decode()
    times = _TIME.findall(out)
    if not times:
        raise RuntimeError("ffmpeg reported no duration")
    h, m, s = times[-1]
    total = int(h) * 3600 + int(m) * 60 + float(s)
    starts = [float(x) for x in _START.findall(out)]
    ends = [float(x) for x in _END.findall(out)]
    first = ends[0] if starts and starts[0] <= 0.01 and ends else 0.0
    last = starts[-1] if starts and (len(ends) < len(starts) or ends[-1] >= total - 0.05) else total
    if last <= first:
        raise RuntimeError("the sample is silent")
    return last - first


def words_per_second(audio: bytes, text: str = SAMPLE_TEXT) -> float:
    return round(len(text.split()) / speech_seconds(audio), 2)


def main() -> None:
    if which("ffmpeg") is None:
        raise SystemExit("ffmpeg is required")
    measure_only = "--measure-only" in sys.argv[1:]
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    if not measure_only:
        from app.providers.bundle import Call, build

        settings = get_settings()
        if not settings.openai_api_key.get_secret_value():
            raise SystemExit("OPENAI_API_KEY is not configured")
        providers = build(settings)
        call = Call(workspace_id="voice-samples", video_id="voice-samples", stage="voice_sample")
        for voice in VOICES:
            clip = providers.synthesize(call, SAMPLE_TEXT, voice["id"])
            mp3 = subprocess.run(_TO_MP3, input=clip.audio, capture_output=True, check=True).stdout
            if not mp3:
                raise RuntimeError(f"ffmpeg produced an empty sample for {voice['id']}")
            (SAMPLES_DIR / f"{voice['id']}.mp3").write_bytes(mp3)
            print(f"wrote {voice['id']}.mp3")

    catalog = [{**v, "wps": words_per_second((SAMPLES_DIR / f"{v['id']}.mp3").read_bytes())} for v in VOICES]
    for voice in catalog:
        print(f"{voice['id']}: {voice['wps']} words/s")
    VOICES_FILE.write_text(json.dumps(catalog, indent=2) + "\n")


if __name__ == "__main__":
    main()
