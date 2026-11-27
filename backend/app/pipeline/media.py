"""Probe, transcode, frame, and render a recording with the ffmpeg binaries.

Transcription uses an injected provider outside stage transactions. AI voice muxes clips from an
injected speaker; without one it raises a terminal ``ProviderError``, never a silent track.
``RecordingTooLong`` is raised from the probed duration before any transcode.
"""

import array
import asyncio
import io
import json
import logging
import re
import subprocess
import sys
import tempfile
import wave
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict
from uuid import UUID

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import Keyframe, PreprocessResult, Proposal, Segment, Word
from app.pipeline.segment import segment
from app.providers.errors import ProviderError, TransportError
from app.providers.retry import retry_transport
from app.runs.lifecycle import RunRef
from app.runs.timeline import Unit, plan_render
from app.runs.voice_clips import (
    ClipRef,
    clip_targets,
    clip_uri,
    failure_marker,
    line_clip_uri,
    read_clip,
    resolve_voice,
    sidecar,
    speakable,
)
from app.shared.config import MAX_RECORDING_SECONDS
from app.shared.storage import GcsStorage

log = logging.getLogger(__name__)

# A tab switch takes a frame or two to paint, so each edge that touches kept footage grows by this.
SELF_PAD_S = 0.2
SELF_MIN_REMAIN_S = 3.0

# Same budget as the graph's RetryPolicy: three attempts, then the error fails the stage.
_SPEAK_ATTEMPTS = 3
_SPEAK_BACKOFF_S = 0.5  # then 1 s: three tries with backoff
Speaker = Callable[[str], tuple[bytes, float]]
Transcriber = Callable[[Path], list[Word]]

# A line clip keeps this much of the pause the voice leaves after its last word: this TTS adds
# 0.5-1.3 s, which one clip per line would pay once per line (line-anchored narration, phase A).
TAIL_S = 0.15
_TAIL_DB = -40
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
class Probe:
    duration: float
    fps: float
    rate: str
    width: int
    height: int
    has_audio: bool
    codec: str = ""


@dataclass(frozen=True)
class Sample:
    frame_id: str
    t: float
    diff: float
    path: Path


class WaveformPeaks(TypedDict):
    rate: int
    peaks: list[float]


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
        raise RuntimeError(f"ffprobe returned no json for {path}") from exc
    streams = data.get("streams") or []
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    if video is None:
        raise RuntimeError(f"no video stream in {path}")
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
    run: RunRef,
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
        if self_spans:
            ready = prepare_self_spans(self_spans, info.duration)
            if ready:
                cut = work / "cut.mp4"
                await _excise(raw, cut, ready, info)
                removed = sum(end - start for start, end in ready)
                log.info("removed %.1fs of the Stepwise screen before preprocessing", removed)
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
        peaks_uri = storage.peaks_uri(run.id)
        peaks = waveform_peaks(wav)
        samples = await sample_frames(mezz, work / "frames")
        changes = await frame_changes(work / "frames", len(samples), info.width, info.height)
        mezz_uri = storage.mezz_uri(run.id)
        audio_uri = storage.audio_uri(run.id)
        await storage.upload_file(mezz_uri, mezz, "video/mp4")
        await storage.upload_file(audio_uri, wav, "audio/wav")
        await storage.put(peaks_uri, json.dumps(peaks, separators=(",", ":")).encode(), "application/json")
        keyframes: list[Keyframe] = []
        for sample, change in zip(samples, changes, strict=True):
            uri = storage.frame_uri(run.id, sample.frame_id)
            await storage.upload_file(uri, sample.path, "image/jpeg")
            keyframes.append(
                Keyframe(frame_id=sample.frame_id, t=sample.t, uri=uri, diff=sample.diff, change=change)
            )
        poster = _choose_poster(samples)
        await storage.upload_file(storage.poster_uri(run.video_id), poster.path, "image/jpeg")
        return PreprocessResult(
            mezz_uri=mezz_uri,
            audio_uri=audio_uri,
            peaks_uri=peaks_uri,
            duration=info.duration,
            fps=info.fps,
            width=info.width,
            height=info.height,
            words=words,
            keyframes=keyframes,
            segments=segment(keyframes, end_s=info.duration, epsilon=_SCENE, words=words),
        )


def gray_changes(raw: bytes, width: int, height: int) -> list[float]:
    """Per grayscale frame, its mean absolute difference to the frame before, 0..1 (the first is 0)."""
    size = width * height
    if size <= 0:
        raise ValueError("frame size must be positive")
    frames = [raw[i : i + size] for i in range(0, len(raw) - size + 1, size)]
    out: list[float] = []
    for k, frame in enumerate(frames):
        if k == 0:
            out.append(0.0)
            continue
        previous = frames[k - 1]
        out.append(sum(abs(a - b) for a, b in zip(frame, previous, strict=True)) / (255 * size))
    return out


def gray_height(width: int, height: int) -> int:
    """The even height of a GRAY_W-wide frame with this aspect."""
    return max(2, round(GRAY_W * height / max(width, 1) / 2) * 2)


async def frame_changes(frames: Path, count: int, width: int, height: int) -> list[float | None]:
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
        return [None] * count
    if len(changes) != count:
        log.warning("measured %d frame changes for %d frames", len(changes), count)
        return [None] * count
    return [round(change, 6) for change in changes]


def silent_wav(rate: int = 24000) -> bytes:
    """A mono 16-bit wav with no samples: the clip of a block that has nothing to say."""
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"")
    return out.getvalue()


def wav_seconds(audio: bytes) -> float:
    """A wav's length from the payload it carries (a streamed header's sizes can be placeholders)."""
    with wave.open(io.BytesIO(audio)) as wf:
        rate, width, channels = wf.getframerate(), wf.getsampwidth(), wf.getnchannels()
        payload = wf.readframes(wf.getnframes())
    if rate <= 0 or width <= 0 or channels <= 0:
        raise ValueError("wav has no sample rate")
    return len(payload) // (width * channels) / rate


def trim_tail(audio: bytes) -> tuple[bytes, float]:
    """A clip (a block's or a line's) without the pause after its last word beyond ``TAIL_S``, and its length.

    Falls back to the clip as spoken when ffmpeg cannot read it or trims it to nothing.
    """
    quiet = f"silenceremove=start_periods=1:start_silence={TAIL_S}:start_threshold={_TAIL_DB}dB"
    done = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "wav",
            "-i",
            "pipe:0",
            "-af",
            f"areverse,{quiet},areverse",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            "pipe:1",
        ],
        input=audio,
        capture_output=True,
        check=False,
    )
    original = wav_seconds(audio)
    if done.returncode != 0 or not done.stdout:
        log.warning("could not trim a voice clip: %s", done.stderr.decode(errors="replace")[-500:])
        return audio, original
    try:
        seconds = wav_seconds(done.stdout)
    except (wave.Error, ValueError, EOFError):
        return audio, original
    if seconds < 0.1 or seconds > original + 1e-6:
        return audio, original
    return done.stdout, seconds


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


def speak_block(
    storage: GcsStorage, run_id: UUID, voice_id: str | None, speaker: Speaker, text: str
) -> float:
    """Store one block's clip, its trailing pause trimmed, and return its measured seconds. A sidecar
    already there is the same clip.

    The wav is written first and the duration sidecar last, the same order as ``ensure_clips``.
    """
    return _store_spoken(storage, clip_uri(storage, run_id, resolve_voice(voice_id), text), speaker, text)


def speak_line(storage: GcsStorage, run_id: UUID, voice_id: str | None, speaker: Speaker, text: str) -> float:
    """Store one anchored line's clip, its trailing pause trimmed, and return its measured seconds."""
    return _store_spoken(
        storage, line_clip_uri(storage, run_id, resolve_voice(voice_id), text), speaker, text
    )


def _store_spoken(storage: GcsStorage, uri: str, speaker: Speaker, text: str) -> float:
    """The clip at ``uri``, spoken and tail-trimmed when it is not stored yet; its measured seconds.

    Empty text is never sent to TTS (a 400 there killed a run): it measures 0 s, which the
    timeline plays as silence. Transport errors are waited out (``retry_transport``).
    """
    if not speakable(text):
        return 0.0
    side = sidecar(uri)
    if storage.exists_sync(side):
        return float(json.loads(storage.download_bytes(side))["duration_s"])
    wav, duration = trimmed(*retry_transport(lambda: speaker(text), what="speech"))
    storage.put_bytes(uri, wav, "audio/wav")
    storage.put_bytes(side, json.dumps({"duration_s": duration}).encode(), "application/json")
    return duration


def trimmed(wav: bytes, spoken_s: float) -> tuple[bytes, float]:
    """A spoken clip as stored: its trailing pause trimmed (``trim_tail``), for blocks and lines alike.

    A payload that is not a readable wav is kept as spoken, with the speaker's measured seconds.
    """
    try:
        wav_seconds(wav)
    except (wave.Error, ValueError, EOFError):
        return wav, spoken_s
    return trim_tail(wav)


async def ensure_clips(
    storage: GcsStorage,
    run_id: UUID,
    proposal: Proposal,
    *,
    voice_id: str,
    speaker: Speaker,
    record_failures: bool = False,
    blocks: Sequence[str] = (),
) -> dict[str, ClipRef]:
    """Synthesize only the clips that are missing. Wav first, then the sidecar that marks it done.

    Keyed by clip key (``voice_clips.clip_targets``): a block's own clip, or ``block_id#k`` for each
    line of an anchored block; every clip's trailing pause is trimmed first (``trimmed``), as in
    ``speak_block`` and ``speak_line``. A block with empty text has no target. ``blocks`` also asks
    for these blocks' own clips. ``record_failures`` (the review voice task): a clip whose speech still fails
    after its three tries gets a failure marker next to its key and the next clip goes on; preview
    lists its block in ``failed_blocks``. Render leaves it off, so a missing clip fails the render.
    """
    failed: list[ProviderError] = []
    clips: dict[str, ClipRef] = {}
    by_text: dict[str, ClipRef] = {}
    for target in clip_targets(storage, run_id, proposal, voice_id, blocks=blocks):
        uri = target.uri
        ref = by_text.get(uri) or await read_clip(storage, uri)
        if ref is None:
            try:
                wav, duration = await _speak(speaker, target.text)
            except ProviderError as exc:
                if not record_failures:
                    raise
                failed.append(exc)
                await _mark_failed(storage, uri, exc)
                continue
            wav, duration = await asyncio.to_thread(trimmed, wav, duration)
            await storage.put(uri, wav, "audio/wav")
            await storage.put(sidecar(uri), json.dumps({"duration_s": duration}).encode(), "application/json")
            ref = ClipRef(uri=uri, duration_s=duration)
        by_text[uri] = ref
        clips[target.key] = ref
    if failed:
        raise failed[0]
    return clips


async def _mark_failed(storage: GcsStorage, uri: str, exc: ProviderError) -> None:
    """Count failures in the marker, so a retry after a new failure gets a distinct task id."""
    marker = failure_marker(uri)
    count = 0
    if await storage.exists(marker):
        raw = await asyncio.to_thread(storage.download_bytes, marker)
        count = int(json.loads(raw).get("failures", 0))
    body = {"failures": count + 1, "retryable": exc.retryable}
    await storage.put(marker, json.dumps(body).encode(), "application/json")


async def render(
    storage: GcsStorage,
    run: RunRef,
    proposal: Proposal,
    output_uri: str,
    *,
    voice: VoiceMode,
    segments: Sequence[Segment],
    speaker: Speaker | None = None,
    voice_id: str = "",
) -> None:
    if voice == "ai" and speaker is None:
        raise ProviderError("speaker is not configured for the AI voice render", retryable=False)
    clips: dict[str, ClipRef] = {}
    if voice == "ai" and speaker is not None:
        # Clips made at review are reused; only missing ones call TTS. They land before final.mp4.
        clips = await ensure_clips(storage, run.id, proposal, voice_id=voice_id, speaker=speaker)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        mezz = work / "mezz.mp4"
        await storage.download_to(storage.mezz_uri(run.id), mezz)
        mezz_info = await probe(mezz)
        fps = mezz_info.fps
        if voice == "ai" and speaker is not None:
            # A block whose lines cannot be placed on the final frame grid plays its own clip.
            units = plan_render(
                proposal, voice=voice, fps=fps, segments=segments, clip_seconds=_seconds(clips)
            )
            missing = sorted(
                {u.block_id for u in units if u.audio == "clip" and u.block_id and u.audio_key not in clips}
            )
            if missing:
                clips |= await ensure_clips(
                    storage, run.id, proposal, voice_id=voice_id, speaker=speaker, blocks=missing
                )
        audio_inputs: dict[str, Path] = {}
        if voice == "ai":
            for index, (key, ref) in enumerate(clips.items()):
                path = work / f"clip-{index}.wav"
                await storage.download_to(ref.uri, path)
                audio_inputs[key] = path
        if voice != "ai":
            if mezz_info.has_audio:
                audio_inputs[_SOURCE] = mezz
            else:
                # Mezzanine made before audio was kept, or a silent recording: use the 16 kHz WAV.
                source = work / "audio.wav"
                await storage.download_to(storage.audio_uri(run.id), source)
                audio_inputs[_SOURCE] = source
        units = plan_render(proposal, voice=voice, fps=fps, segments=segments, clip_seconds=_seconds(clips))
        out = work / "final.mp4"
        await _encode(mezz, audio_inputs, units, out, fps)
        await storage.upload_file(output_uri, out, "video/mp4")
        poster = work / "poster.jpg"
        await _poster(out, poster)
        await storage.upload_file(storage.output_poster_uri(run.id, proposal.version), poster, "image/jpeg")


def _seconds(clips: Mapping[str, ClipRef]) -> dict[str, float]:
    return {key: ref.duration_s for key, ref in clips.items()}


async def _speak(speaker: Speaker, text: str) -> tuple[bytes, float]:
    """One clip from TTS. Transport errors are waited out (``retry_transport``), then raised; other
    retryable errors get three tries with a short backoff. Empty text is never sent: it is silence."""
    if not speakable(text):
        return silent_wav(), 0.0
    error: ProviderError | None = None
    for attempt in range(_SPEAK_ATTEMPTS):
        if attempt:
            await asyncio.sleep(_SPEAK_BACKOFF_S * 2 ** (attempt - 1))
        try:
            return await asyncio.to_thread(retry_transport, lambda: speaker(text), what="speech")
        except TransportError:
            raise
        except ProviderError as exc:
            if not exc.retryable:
                raise
            error = exc
    assert error is not None
    raise error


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
        f"select='eq(n,0)+gte(t-prev_selected_t,1)+gt(scene,{_num(_SCENE)})',"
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


def _graph(units: Sequence[Unit], audio_index: Mapping[str, int], fps: float) -> str:
    """One picture+sound pair per unit, both pinned to the unit's exact length, then concat."""
    chains: list[str] = []
    pairs: list[str] = []
    for i, unit in enumerate(units):
        labels: list[str] = []
        for j, piece in enumerate(unit.pieces):
            start, end = piece.src
            steps = [f"trim=start={_num(start)}:end={_num(end)}", "setpts=PTS-STARTPTS"]
            if piece.speed != 1.0:
                # Back to the source frame rate, so a sped piece has exactly seconds * fps frames.
                steps.extend([f"setpts=PTS/{_num(piece.speed)}", f"fps={_num(fps)}"])
            if piece.freeze_s > 0:
                steps.append(f"tpad=stop_mode=clone:stop_duration={_num(piece.freeze_s)}")
            steps.append(f"trim=duration={_num(piece.seconds)}")
            chains.append(f"[0:v]{','.join(steps)}[v{i}p{j}]")
            labels.append(f"[v{i}p{j}]")
        video = labels[0]
        if len(labels) > 1:
            chains.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0[v{i}]")
            video = f"[v{i}]"
        if unit.audio == "source":
            piece = unit.pieces[0]
            start, end = piece.src
            sound = (
                f"[{audio_index[_SOURCE]}:a]atrim=start={_num(start)}:end={_num(end)},asetpts=PTS-STARTPTS"
            )
            if piece.speed != 1.0:
                sound += f",atempo={_num(piece.speed)}"
        elif unit.audio == "clip" and unit.audio_key is not None:
            sound = f"[{audio_index[unit.audio_key]}:a]asetpts=PTS-STARTPTS"
            if unit.audio_offset > 0:
                # A line's lead-in: the viewer sees the moment, then hears it.
                sound += f",adelay={round(unit.audio_offset * 1000)}:all=1"
        else:
            sound = f"anullsrc=r={OUT_SAMPLE_RATE}:cl=mono"
        # Pinning each sound to its picture keeps rounding from adding up across hundreds of cuts.
        fmt = f"aformat=sample_rates={OUT_SAMPLE_RATE}:channel_layouts=mono"
        sound += f",{fmt},apad,atrim=end={_num(unit.seconds)}[a{i}]"
        chains.append(sound)
        pairs.append(f"{video}[a{i}]")
    chains.append(f"{''.join(pairs)}concat=n={len(units)}:v=1:a=1[v][aj]")
    chains.append(f"[aj]{_LOUDNESS}[a]")
    return ";".join(chains)


async def _encode(
    mezz: Path, audio: Mapping[str, Path], units: Sequence[Unit], out: Path, fps: float
) -> None:
    units = [unit for unit in units if unit.pieces]
    if not units or sum(unit.seconds for unit in units) <= 0:
        raise RuntimeError("edit plan has nothing to render")
    args = ["-i", str(mezz)]
    index: dict[str, int] = {}
    for key, path in audio.items():
        index[key] = len(index) + 1
        args.extend(["-i", str(path)])
    await _ffmpeg(
        *args,
        "-filter_complex",
        _graph(units, index, fps),
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(out),
    )


async def _poster(video: Path, dest: Path) -> None:
    await _ffmpeg("-i", str(video), "-frames:v", "1", str(dest))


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


async def _ffmpeg(*args: str, cwd: Path | None = None) -> None:
    await _exec("ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args, cwd=cwd)


async def _exec(*args: str, cwd: Path | None = None) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        detail = (stderr or stdout).decode(errors="replace")[-2000:]
        raise RuntimeError(f"{args[0]} exited {proc.returncode}: {detail}")
    return stdout


def _read_frames(dest: Path) -> list[Sample]:
    meta = dest / "meta.txt"
    text = meta.read_text() if meta.exists() else ""
    scores = _scene_scores(text)
    frames = sorted((path for path in dest.glob("f*.jpg")), key=lambda path: int(path.stem[1:]))
    if not frames:
        raise RuntimeError("ffmpeg produced no frames")
    if len(scores) != len(frames):
        raise RuntimeError(f"frame metadata count {len(scores)} != {len(frames)} images\n{text[:500]}")
    return [
        Sample(frame_id=path.stem, t=t, diff=diff, path=path)
        for path, (t, diff) in zip(frames, scores, strict=True)
    ]


async def _duration(path: Path, data: dict[str, Any], video: dict[str, Any]) -> float:
    candidates = ((data.get("format") or {}).get("duration"), video.get("duration"))
    for raw in candidates:
        if raw is None:
            continue
        duration = float(raw)
        if duration > 0:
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
    raise RuntimeError("ffprobe returned no duration")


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
    raise RuntimeError("video stream has no frame rate")


def _mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _num(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text or "0"
