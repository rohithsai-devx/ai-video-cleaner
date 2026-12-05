"""Probe, transcode and frame a recording with the ffmpeg binaries.

Transcription uses an injected provider outside transactions. ``RecordingTooLong`` is raised from the
probed duration before any transcode.
"""

import array
import asyncio
import json
import logging
import re
import sys
import tempfile
import wave
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict
from uuid import UUID

from app.contracts.pipeline import Keyframe, PreprocessResult, Word
from app.pipeline.segment import segment
from app.providers.errors import ProviderError
from app.providers.retry import retry_transport
from app.shared.config import MAX_RECORDING_SECONDS
from app.shared.ffmpeg import MediaError as MediaError
from app.shared.ffmpeg import Probe as Probe
from app.shared.ffmpeg import _exec, _ffmpeg, probe
from app.shared.storage import GcsStorage

log = logging.getLogger(__name__)

# A tab switch takes a frame or two to paint, so each edge that touches kept footage grows by this.
SELF_PAD_S = 0.2
SELF_MIN_REMAIN_S = 3.0

Transcriber = Callable[[Path], list[Word]]

GRAY_W = 64  # Keyframe.change compares frames at this width, in grayscale

# Same epsilon ``segment`` uses. Scene frames above this become segment cuts.
_SCENE = 0.3
_PTS = re.compile(r"pts_time:([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
_SCORE = re.compile(r"lavfi\.scene_score=(\S+)")


class RecordingTooLong(Exception):
    """Probed duration is over MAX_RECORDING_SECONDS. Raised before any transcode."""

    def __init__(self, duration: float) -> None:
        self.duration = duration
        super().__init__(f"recording is {duration:.1f}s, longer than {MAX_RECORDING_SECONDS}s")


def guard_duration(duration: float) -> None:
    if duration > MAX_RECORDING_SECONDS:
        raise RecordingTooLong(duration)


@dataclass(frozen=True)
class Sample:
    frame_id: str
    t: float
    diff: float
    path: Path


class WaveformPeaks(TypedDict):
    rate: int
    peaks: list[float]


def prepare_self_spans(spans: Sequence[Sequence[float]], duration: float) -> list[tuple[float, float]] | None:
    """Pad, clamp and merge recorder spans. None means the guard refused the cut."""
    padded: list[tuple[float, float]] = []
    for raw_span in spans:
        start, end = float(raw_span[0]), float(raw_span[1])
        if start > 0:
            start -= SELF_PAD_S
        if end < duration:
            end += SELF_PAD_S
        start = min(max(start, 0.0), duration)
        end = min(max(end, 0.0), duration)
        if end > start:
            padded.append((start, end))
    merged = _merge_spans(padded)
    covered = sum(end - start for start, end in merged)
    if not merged:
        return []
    if covered > duration * 0.5 or duration - covered < SELF_MIN_REMAIN_S:
        log.info("ignoring self spans; they would remove %.1fs of %.1fs", covered, duration)
        return None
    return merged


def _merge_spans(spans: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    ordered = sorted(spans)
    if not ordered:
        return []
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _kept(spans: Sequence[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    cursor = 0.0
    kept: list[tuple[float, float]] = []
    for start, end in spans:
        if start > cursor:
            kept.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < duration:
        kept.append((cursor, duration))
    return [(start, end) for start, end in kept if end - start > 0.01]


async def _excise(src: Path, dest: Path, spans: Sequence[tuple[float, float]], info: Probe) -> None:
    """Cut picture and sound together. The result is still a raw file for ``transcode``."""
    keeps = _kept(spans, info.duration)
    parts: list[str] = []
    for index, (start, end) in enumerate(keeps):
        parts.append(f"[0:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS[v{index}]")
        if info.has_audio:
            parts.append(f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{index}]")
    count = len(keeps)
    if info.has_audio:
        joined = "".join(f"[v{index}][a{index}]" for index in range(count))
        parts.append(f"{joined}concat=n={count}:v=1:a=1[v][a]")
        maps = ["-map", "[v]", "-map", "[a]", "-c:a", "aac"]
    else:
        joined = "".join(f"[v{index}]" for index in range(count))
        parts.append(f"{joined}concat=n={count}:v=1:a=0[v]")
        maps = ["-map", "[v]", "-an"]
    await _ffmpeg(
        "-i",
        str(src),
        "-filter_complex",
        ";".join(parts),
        *maps,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(dest),
    )


async def preprocess(
    storage: GcsStorage,
    video_id: UUID,
    raw_uri: str,
    *,
    transcribe: Transcriber | None = None,
    self_spans: Sequence[Sequence[float]] | None = None,
) -> PreprocessResult:
    if transcribe is None:
        raise ProviderError("transcriber is not configured for media preprocessing", retryable=False)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        raw = work / "raw"
        await storage.download_to(raw_uri, raw)
        info = await probe(raw)
        guard_duration(info.duration)
        removed_spans = (prepare_self_spans(self_spans, info.duration) or []) if self_spans else []
        if removed_spans:
            cut = work / "cut.mp4"
            await _excise(raw, cut, removed_spans, info)
            raw = cut
            info = await probe(raw)
        mezz = work / "mezz.mp4"
        wav = work / "audio.wav"
        await transcode(raw, mezz, wav, info)
        words: list[Word] = []
        if info.has_audio:
            compressed = work / "audio.mp3"
            await _ffmpeg("-i", str(wav), "-b:a", "24k", str(compressed))
            # Zero words means no speech; the agent then writes the script from the video alone.
            words = await asyncio.to_thread(
                retry_transport, lambda: transcribe(compressed), what="transcription"
            )
        peaks_uri = storage.peaks_uri(video_id)
        peaks = await asyncio.to_thread(waveform_peaks, wav)
        loudness = await measure_loudness(wav) if info.has_audio else None
        samples = await sample_frames(mezz, work / "frames")
        changes = await frame_changes(work / "frames", len(samples), info.width, info.height)
        mezz_uri = storage.mezz_uri(video_id)
        audio_uri = storage.audio_uri(video_id)
        await storage.upload_file(mezz_uri, mezz, "video/mp4")
        await storage.upload_file(audio_uri, wav, "audio/wav")
        await storage.put(peaks_uri, json.dumps(peaks, separators=(",", ":")).encode(), "application/json")
        keyframes: list[Keyframe] = []
        for sample, (change, cursor_hint) in zip(samples, changes, strict=True):
            uri = storage.frame_uri(video_id, sample.frame_id)
            await storage.upload_file(uri, sample.path, "image/jpeg")
            keyframes.append(
                Keyframe(
                    frame_id=sample.frame_id,
                    t=sample.t,
                    uri=uri,
                    diff=sample.diff,
                    change=change,
                    cursor_hint=cursor_hint,
                )
            )
        poster = _choose_poster(samples)
        await storage.upload_file(storage.poster_uri(video_id), poster.path, "image/jpeg")
        return PreprocessResult(
            mezz_uri=mezz_uri,
            audio_uri=audio_uri,
            peaks_uri=peaks_uri,
            duration=info.duration,
            fps=info.fps,
            width=info.width,
            height=info.height,
            loudness_lufs=loudness,
            removed_spans=removed_spans,
            words=words,
            keyframes=keyframes,
            segments=segment(keyframes, end_s=info.duration, epsilon=_SCENE, words=words),
        )


type FrameChange = tuple[float | None, tuple[float, float] | None]


def gray_changes(raw: bytes, width: int, height: int) -> list[FrameChange]:
    """Mean change and the center of a concentrated change in an 8x8 pixel region, if any."""
    size = width * height
    if size <= 0:
        raise ValueError("frame size must be positive")
    out: list[FrameChange] = []
    for offset in range(0, len(raw) - size + 1, size):
        if offset == 0:
            out.append((0.0, None))
            continue
        frame = raw[offset : offset + size]
        previous = raw[offset - size : offset]
        differences = [abs(a - b) for a, b in zip(frame, previous, strict=True)]
        total = sum(differences)
        change = total / (255 * size)
        hint = None
        if 0.0001 <= change <= 0.05:
            tiles: dict[tuple[int, int], int] = {}
            for index, delta in enumerate(differences):
                if delta >= 12:
                    tile = ((index % width) // 8, (index // width) // 8)
                    tiles[tile] = tiles.get(tile, 0) + delta
            if tiles:
                x, y = max(tiles, key=lambda tile: tiles[tile])
                if tiles[x, y] >= total * 0.3:
                    hint = (min(x * 8 + 4, width) / width, min(y * 8 + 4, height) / height)
        out.append((round(change, 6), hint))
    return out


def gray_height(width: int, height: int) -> int:
    """The even height of a GRAY_W-wide frame with this aspect."""
    return max(2, round(GRAY_W * height / max(width, 1) / 2) * 2)


async def frame_changes(frames: Path, count: int, width: int, height: int) -> list[FrameChange]:
    """``Keyframe.change`` for each sampled frame (f0001.jpg, ...), in order. None for all when the
    frames cannot be read back: moments are an enhancement, never a reason to fail preprocessing."""
    tall = gray_height(width, height)
    try:
        raw = await _exec(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            "f%04d.jpg",
            "-vf",
            f"scale={GRAY_W}:{tall},format=gray",
            "-f",
            "rawvideo",
            "pipe:",
            cwd=frames,
        )
        changes = await asyncio.to_thread(gray_changes, raw, GRAY_W, tall)
    except (OSError, RuntimeError, ValueError):
        log.warning("could not measure frame changes in %s", frames, exc_info=True)
        return [(None, None)] * count
    if len(changes) != count:
        log.warning("measured %d frame changes for %d frames", len(changes), count)
        return [(None, None)] * count
    return changes


def waveform_peaks(path: Path, *, rate: int = 50) -> WaveformPeaks:
    """Absolute maximum in each window, normalized to 0..1 from the preprocessed PCM WAV."""
    if rate <= 0:
        raise ValueError("peak rate must be positive")
    peaks: list[float] = []
    with wave.open(str(path), "rb") as source:
        if source.getnchannels() != 1 or source.getsampwidth() != 2 or source.getframerate() <= 0:
            raise ValueError("waveform peaks require a mono 16-bit PCM WAV")
        frames_per_window = max(1, round(source.getframerate() / rate))
        while payload := source.readframes(frames_per_window):
            samples = array.array("h")
            samples.frombytes(payload)
            if sys.byteorder == "big":
                samples.byteswap()
            peaks.append(max(abs(value) for value in samples) / 32768.0)
    return {"rate": rate, "peaks": peaks}


async def measure_loudness(path: Path) -> float | None:
    report = await _exec(
        "ffmpeg", "-v", "error", "-i", str(path),
        "-af", "ebur128=metadata=1,ametadata=mode=print:key=lavfi.r128.I:file=-",
        "-f", "null", "-",
    )  # fmt: skip
    levels = re.findall(rb"lavfi\.r128\.I=(-?\d+\.\d+)", report)
    level = float(levels[-1]) if levels else -70.0
    return level if level > -70.0 else None


async def transcode(src: Path, mezz: Path, wav: Path, info: Probe) -> None:
    audio = ["-c:a", "aac", "-ar", str(OUT_SAMPLE_RATE), "-ac", "1"] if info.has_audio else ["-an"]
    await _ffmpeg(
        "-i",
        str(src),
        *audio,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-movflags",
        "+faststart",
        "-r",
        info.rate,
        str(mezz),
    )
    if info.has_audio:
        rate = str(WAV_SAMPLE_RATE)
        await _ffmpeg("-i", str(src), "-vn", "-ac", "1", "-ar", rate, "-c:a", "pcm_s16le", str(wav))
    else:
        await _silence(wav, info.duration, WAV_SAMPLE_RATE)


async def sample_frames(mezz: Path, dest: Path) -> list[Sample]:
    await asyncio.to_thread(_mkdir, dest)
    await _ffmpeg("-i", str(mezz), "-vf", _frame_filter(), "-fps_mode", "vfr", "f%04d.jpg", cwd=dest)
    return await asyncio.to_thread(_read_frames, dest)


def _scene_scores(text: str) -> list[tuple[float, float]]:
    pairs: list[tuple[float, float]] = []
    pending_t: float | None = None
    pending_score: float | None = None

    def flush() -> None:
        nonlocal pending_t, pending_score
        if pending_t is None:
            return
        pairs.append((pending_t, 0.0 if pending_score is None else pending_score))
        pending_t = None
        pending_score = None

    for line in text.splitlines():
        pts = _PTS.search(line)
        if pts:
            flush()
            pending_t = float(pts.group(1))
        score = _SCORE.search(line)
        if score and pending_t is not None and pending_score is None:
            raw = score.group(1)
            pending_score = 0.0 if raw.lower() == "nan" else float(raw)
    flush()
    return pairs


def _choose_poster(samples: Sequence[Sample]) -> Sample:
    changed = [sample for sample in samples if sample.diff > _SCENE]
    if changed:
        return max(changed, key=lambda sample: (sample.diff, -sample.t))
    return min(samples, key=lambda sample: (abs(sample.t - 1.0), sample.t))


def _frame_filter() -> str:
    # About 1 fps, plus frames whose scene score exceeds the segment epsilon.
    return (
        f"select='eq(n,0)+gte(t-prev_selected_t,1)+gt(scene,{_num(_SCENE)})*gte(t-prev_selected_t,0.25)',"
        "metadata=mode=print:file=meta.txt"
    )


_SOURCE = "source"
OUT_SAMPLE_RATE = 48000  # rendered audio: 48 kHz mono
WAV_SAMPLE_RATE = 16000  # transcription input, unchanged
# Single-pass loudnorm overshoots its TP target and the AAC encode adds more; on real renders the
# output peaked at -0.9..+0.3 dBTP. A sample-peak limiter at about -3 dBFS, run at loudnorm's 192 kHz
# output (so inter-sample peaks are seen), keeps the encoded true peak under -1 dBTP.
# level=false stops alimiter from auto-boosting its output.
_LOUDNESS = f"loudnorm=I=-16:TP=-1.5:LRA=11,alimiter=limit=0.708:level=false,aresample={OUT_SAMPLE_RATE}"


async def _silence(path: Path, seconds: float, rate: int = OUT_SAMPLE_RATE) -> None:
    # lavfi -t 0 writes no file.
    await _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=sample_rate={rate}:channel_layout=mono",
        "-t",
        _num(max(seconds, 0.05)),
        "-c:a",
        "pcm_s16le",
        str(path),
    )


def _read_frames(dest: Path) -> list[Sample]:
    meta = dest / "meta.txt"
    text = meta.read_text() if meta.exists() else ""
    scores = _scene_scores(text)
    frames = sorted((path for path in dest.glob("f*.jpg")), key=lambda path: int(path.stem[1:]))
    if not frames:
        raise MediaError("ffmpeg produced no frames")
    if len(scores) != len(frames):
        raise MediaError(f"frame metadata count {len(scores)} != {len(frames)} images\n{text[:500]}")
    return [
        Sample(frame_id=path.stem, t=t, diff=diff, path=path)
        for path, (t, diff) in zip(frames, scores, strict=True)
    ]


def _mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _num(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text or "0"
