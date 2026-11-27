"""ffmpeg preprocess and render. The 900s guard is a number. ffmpeg cases skip when the binary is absent."""

import asyncio
import hashlib
import io
import json
import math
import re
import shutil
import struct
import wave
from collections.abc import Callable
from os import PathLike, fspath
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr

from app.contracts.pipeline import (
    Drop,
    EditPlan,
    EDLEntry,
    FixOptions,
    PreprocessResult,
    Proposal,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    TranscriptContext,
    Word,
)
from app.pipeline import media
from app.pipeline.media import Probe, RecordingTooLong, _duration, _scene_scores, guard_duration, plan_render
from app.pipeline.media_engines import MediaEngines
from app.providers.bundle import CallLog, Clip, Providers, build
from app.providers.errors import ProviderError
from app.runs.lifecycle import RunRef
from app.runs.timeline import MIN_SPEED, original_units
from app.shared.config import MAX_RECORDING_SECONDS, Settings
from app.shared.storage import GcsStorage
from tests.fixtures.engines import FixtureEngines
from tests.fixtures.stubs import stub_words

_FFMPEG_MISSING = shutil.which("ffmpeg") is None
_RUN = RunRef(
    id=UUID("00000000-0000-4000-8000-000000000001"),
    workspace_id=UUID("00000000-0000-4000-8000-000000000002"),
    video_id=UUID("00000000-0000-4000-8000-000000000003"),
    status="queued",
    stage=None,
    attempt=1,
    mode="review",
    duration_s=None,
)


def _expect_spans(got: list[tuple[float, float]] | None, *expected: tuple[float, float]) -> None:
    assert got is not None and len(got) == len(expected)
    for (start, end), (want_start, want_end) in zip(got, expected, strict=True):
        assert start == pytest.approx(want_start)
        assert end == pytest.approx(want_end)


def test_prepare_self_spans_pads_clamps_and_merges() -> None:
    _expect_spans(media.prepare_self_spans([[0, 2]], 6), (0.0, 2.2))
    _expect_spans(media.prepare_self_spans([[2, 4]], 10), (1.8, 4.2))
    # The end past the recording is clamped, and padding pulls the start back.
    _expect_spans(media.prepare_self_spans([[9.9, 10.4]], 10), (9.7, 10.0))
    # Padding makes these two overlap, so they become one span.
    _expect_spans(media.prepare_self_spans([[1, 2], [2.1, 3]], 10), (0.8, 3.2))


def test_prepare_self_spans_ignores_a_cut_that_removes_too_much() -> None:
    assert media.prepare_self_spans([[0, 11]], 20) is None  # more than half
    assert media.prepare_self_spans([[0, 2.2]], 5) is None  # under 3s would remain
    _expect_spans(media.prepare_self_spans([[0, 4.8]], 10), (0.0, 5.0))  # exactly half stays


def test_duration_guard_rejects_over_900_seconds() -> None:
    assert MAX_RECORDING_SECONDS == 900
    assert guard_duration(900) is None
    with pytest.raises(RecordingTooLong) as raised:
        guard_duration(901)
    assert raised.value.duration == 901


def test_scene_scores_pair_time_with_diff() -> None:
    text = "\n".join(
        [
            "frame:0    pts:0       pts_time:0",
            "lavfi.scene_score=0.000000",
            "frame:1    pts:10000   pts_time:1",
            "lavfi.scene_score=0.910000",
            "frame:2    pts:20000   pts_time:2.5",
            "lavfi.scene_score=nan",
            "frame:3    pts:30000   pts_time:3",
            "frame:4    pts:40000   pts_time:4",
            "lavfi.scene_score=0.400000",
        ]
    )
    assert _scene_scores(text) == [(0.0, 0.0), (1.0, 0.91), (2.5, 0.0), (3.0, 0.0), (4.0, 0.4)]


def test_media_object_keys() -> None:
    storage = GcsStorage(bucket="b", emulator_host="localhost:9")
    run_id = UUID("00000000-0000-4000-8000-000000000010")
    assert storage.mezz_uri(run_id) == f"gs://b/runs/{run_id}/pre/mezz.mp4"
    assert storage.audio_uri(run_id) == f"gs://b/runs/{run_id}/pre/audio.wav"
    assert storage.frame_uri(run_id, "f0001") == f"gs://b/runs/{run_id}/pre/frames/f0001.jpg"
    assert storage.output_poster_uri(run_id, 3) == f"gs://b/runs/{run_id}/post/v3/poster.jpg"


def _read(path: Path) -> bytes:
    return path.read_bytes()


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)


async def test_file_transfer_streams_a_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class _Blob:
        def upload_from_filename(self, filename: str, content_type: str | None = None) -> None:
            seen["upload"] = (filename, content_type)
            seen["data"] = Path(filename).read_bytes()

        def download_to_filename(self, filename: str) -> None:
            seen["download"] = filename
            Path(filename).write_bytes(seen["data"])

    def _blob(self: GcsStorage, key: str) -> _Blob:
        seen["key"] = key
        return _Blob()

    monkeypatch.setattr(GcsStorage, "_blob", _blob)
    storage = GcsStorage(bucket="b", emulator_host="localhost:9")
    src = tmp_path / "clip.mp4"
    payload = b"mp4-bytes-not-passed-as-a-buffer"
    await asyncio.to_thread(_write, src, payload)
    uri = storage.mezz_uri("run-1")
    await storage.upload_file(uri, src, "video/mp4")
    dst = tmp_path / "out.mp4"
    await storage.download_to(uri, dst)
    assert seen["key"] == "runs/run-1/pre/mezz.mp4"
    assert seen["upload"] == (str(src), "video/mp4")
    assert seen["download"] == str(dst)
    assert await asyncio.to_thread(_read, dst) == payload
    with pytest.raises(ValueError):
        await storage.download_to("gs://other/x", dst)
    with pytest.raises(ValueError):
        await storage.upload_file("gs://other/x", src, "video/mp4")


async def test_propose_requires_a_provider_bundle() -> None:
    """No bundle means a terminal provider error, the same rule as a missing transcriber."""
    storage = GcsStorage(bucket="b", emulator_host="localhost:9")
    pre = PreprocessResult(
        mezz_uri="m",
        audio_uri="a",
        duration=5,
        fps=1,
        width=1,
        height=1,
        words=stub_words(5),
        keyframes=[],
        segments=[],
    )
    with pytest.raises(ProviderError, match="provider bundle is not configured") as raised:
        await MediaEngines(storage).propose(
            _RUN,
            pre,
            voice="ai",
            fix_options=FixOptions(pauses=False, filler=False, retakes=False, slow_parts=False),
        )
    assert raised.value.retryable is False


def _spans(units: list[Any]) -> list[tuple[str, list[tuple[float, float]]]]:
    return [(unit.audio, [piece.src for piece in unit.pieces]) for unit in units]


def test_ai_voice_shares_the_clip_across_the_blocks_entries() -> None:
    proposal = _blocks(duration=4, cuttable=True, min_dur=0.3, est_dur=2, parts=2)
    units = plan_render(proposal, voice="ai", fps=10, segments=[])
    assert _spans(units) == [("clip", [(0.0, 1.0), (2.0, 3.0)])]
    assert units[0].seconds == 2


def test_ai_voice_pads_the_clip_under_an_uncuttable_span() -> None:
    proposal = _blocks(duration=4, cuttable=False, min_dur=4, est_dur=2)
    [unit] = plan_render(proposal, voice="ai", fps=10, segments=[])
    assert unit.pieces[0].src == (0.0, 4.0) and unit.pieces[0].speed == 1
    assert unit.seconds == 4  # the 2 s clip is padded, so the next block still starts on time


def test_ai_voice_fits_the_spoken_duration() -> None:
    proposal = _blocks(duration=4, cuttable=True, min_dur=0.3, est_dur=2)
    [unit] = plan_render(proposal, voice="ai", fps=10, clip_seconds={"b1": 0.5}, segments=[])
    assert unit.pieces[0].src == (0.0, 0.5)


def test_ai_voice_overflow_holds_the_last_frame() -> None:
    """Narration longer than the picture slows it to MIN_SPEED, then holds a frame; never truncates (DC4)."""
    proposal = _blocks(duration=4, cuttable=False, min_dur=4, est_dur=6)
    [unit] = plan_render(proposal, voice="ai", fps=10, segments=[])
    assert unit.pieces[-1].speed == pytest.approx(MIN_SPEED)
    assert unit.pieces[-1].freeze_s == pytest.approx(6 - 4 / MIN_SPEED) and unit.seconds == pytest.approx(6)


def test_original_voice_removes_drops_from_both_tracks_at_the_agents_speed() -> None:
    proposal = _blocks(duration=4, cuttable=False, min_dur=4, est_dur=4, drops=[(1.0, 2.0)])
    units = plan_render(proposal, voice="original", fps=10, segments=[])
    assert _spans(units) == [("source", [(0.0, 1.0)]), ("source", [(2.0, 4.0)])]
    assert all(piece.speed == 1 for unit in units for piece in unit.pieces)


def _write_raw(path: str) -> None:
    Path(path).write_bytes(b"x")


class _Seed(GcsStorage):
    def __init__(self) -> None:
        super().__init__(bucket="b", emulator_host="localhost:9")

    async def download_to(self, uri: str, path: str | PathLike[str]) -> None:
        del uri
        await asyncio.to_thread(_write_raw, fspath(path))


async def test_over_cap_raises_before_transcode(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_probe(path: Path) -> Probe:
        del path
        return Probe(duration=901, fps=30, rate="30/1", width=16, height=16, has_audio=True)

    async def fake_transcode(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("transcode ran")

    monkeypatch.setattr(media, "probe", fake_probe)
    monkeypatch.setattr(media, "transcode", fake_transcode)

    def no_http(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"STT requested before duration guard: {request.url}")

    settings = Settings(database_url_api="postgresql://app_api@localhost/avc", jwt_secret=SecretStr("k" * 16))
    bundle = build(settings, transport=httpx.MockTransport(no_http))
    with pytest.raises(RecordingTooLong) as raised:
        await MediaEngines(_Seed(), bundle).preprocess(_RUN, "gs://b/videos/x/raw.webm")
    assert raised.value.duration == 901


async def test_preprocess_requires_a_transcriber() -> None:
    with pytest.raises(ProviderError, match="transcriber is not configured") as raised:
        await MediaEngines(_Seed()).preprocess(_RUN, "gs://b/videos/x/raw.webm")
    assert raised.value.retryable is False

    with pytest.raises(ProviderError, match="transcriber is not configured") as raised:
        await media.preprocess(_Seed(), _RUN, "gs://b/videos/x/raw.webm")
    assert raised.value.retryable is False


async def test_duration_at_the_cap_reaches_transcode(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_probe(path: Path) -> Probe:
        del path
        return Probe(duration=900, fps=30, rate="30/1", width=16, height=16, has_audio=True)

    async def fake_transcode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("stop")

    monkeypatch.setattr(media, "probe", fake_probe)
    monkeypatch.setattr(media, "transcode", fake_transcode)
    with pytest.raises(RuntimeError, match="stop"):
        await MediaEngines(_Seed(), _stt(lambda _path: [Word(w="hello", start=0, end=0.5)])).preprocess(
            _RUN, "gs://b/videos/x/raw.webm"
        )


async def test_duration_prefers_the_header_and_never_scans_packets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("packet scan ran")

    monkeypatch.setattr(media, "_exec", fail)
    assert await _duration(Path("raw"), {"format": {"duration": "12.5"}}, {"duration": None}) == 12.5
    assert await _duration(Path("raw"), {}, {"duration": "11"}) == 11


async def test_duration_falls_back_to_the_last_video_packet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[object, ...]] = []

    async def scan(*args: object, **_kwargs: object) -> bytes:
        calls.append(args)
        return b"0.000000\n\n0.500000\n2.000000\n"

    monkeypatch.setattr(media, "_exec", scan)
    assert await _duration(Path("raw"), {}, {"duration": None}) == 2.0
    assert len(calls) == 1 and "packet=pts_time" in calls[0]

    async def empty(*_args: object, **_kwargs: object) -> bytes:
        return b""

    monkeypatch.setattr(media, "_exec", empty)
    with pytest.raises(RuntimeError, match="no duration"):
        await _duration(Path("raw"), {}, {})


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_probe_reads_packets_when_the_webm_header_has_no_duration(tmp_path: Path) -> None:
    # A non-seekable webm (what MediaRecorder produces) carries no duration element.
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=160x120:r=10:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=16000:duration=2",
        "-c:v",
        "libvpx",
        "-c:a",
        "libopus",
        "-f",
        "webm",
        "pipe:1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    data, err = await proc.communicate()
    assert proc.returncode == 0, err.decode(errors="replace")[-2000:]
    await asyncio.to_thread(_write, tmp_path / "raw.webm", data)
    info = await media.probe(tmp_path / "raw.webm")
    assert info.duration == pytest.approx(2, abs=0.2)
    assert info.codec == "vp8"
    assert (info.width, info.height) == (160, 120)
    assert info.has_audio


class _Disk(GcsStorage):
    def __init__(self, root: Path) -> None:
        super().__init__(bucket="media-test", emulator_host="localhost:9")
        self.root = root
        self.uploads: list[str] = []

    def _local(self, uri: str) -> Path:
        key = self._own_key(uri)
        if key is None:
            raise ValueError(uri)
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def seed(self, uri: str, src: Path) -> None:
        self._local(uri).write_bytes(src.read_bytes())

    async def exists(self, uri: str) -> bool:
        return self._local(uri).exists()

    def download_bytes(self, uri: str) -> bytes:
        return self._local(uri).read_bytes()

    def _copy_down(self, uri: str, filename: str) -> None:
        Path(filename).write_bytes(self._local(uri).read_bytes())

    def _copy_up(self, uri: str, filename: str) -> None:
        self.uploads.append(uri)
        self._local(uri).write_bytes(Path(filename).read_bytes())

    async def download_to(self, uri: str, path: str | PathLike[str]) -> None:
        await asyncio.to_thread(self._copy_down, uri, fspath(path))

    async def upload_file(self, uri: str, path: str | PathLike[str], content_type: str) -> None:
        del content_type
        await asyncio.to_thread(self._copy_up, uri, fspath(path))

    async def put(self, uri: str, data: bytes, content_type: str) -> None:
        del content_type
        self.uploads.append(uri)
        await asyncio.to_thread(self._local(uri).write_bytes, data)


async def _bin(*args: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _stdout, err = await proc.communicate()
    assert proc.returncode == 0, err.decode(errors="replace")[-2000:]


async def _clip(path: Path) -> None:
    await _bin(
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=160x120:r=10:d=2",
        "-f",
        "lavfi",
        "-i",
        "color=c=white:s=160x120:r=10:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=16000:duration=4",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]",
        "-map",
        "[v]",
        "-map",
        "2:a",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(path),
    )


async def _level(path: Path, at: float) -> float:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(path),
        "-ss",
        f"{at:.3f}",
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "pipe:1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    raw, err = await proc.communicate()
    assert proc.returncode == 0 and raw, err.decode(errors="replace")[-500:]
    return sum(raw[:3]) / 3


def _magic(path: Path) -> bytes:
    return path.read_bytes()[:2]


def _size(path: Path) -> int:
    return path.stat().st_size


_SCRIPTED_WORDS = [Word(w="first", start=0.19, end=0.44), Word(w="second", start=2.13, end=2.57)]


class _Transcribes:
    """A provider bundle that only transcribes, from the compressed audio file's path."""

    def __init__(self, fn: Callable[[Path], list[Word]]) -> None:
        self._fn = fn

    def transcribe(self, call: Any, audio_uri: str) -> list[Word]:
        assert call.stage == "transcribe"
        return self._fn(Path(audio_uri))


def _stt(fn: Callable[[Path], list[Word]]) -> Providers:
    return cast(Providers, _Transcribes(fn))


def _scripted_transcribe(path: Path) -> list[Word]:
    assert path.name == "audio.mp3"
    assert path.is_file()
    return _SCRIPTED_WORDS


@pytest.fixture
async def preprocessed(tmp_path: Path) -> tuple[MediaEngines, _Disk, RunRef, PreprocessResult]:
    storage = _Disk(tmp_path / "obj")
    raw = tmp_path / "raw.mp4"
    await _clip(raw)
    await asyncio.to_thread(storage.seed, storage.raw_uri(_RUN.video_id), raw)
    engines = MediaEngines(storage, _stt(_scripted_transcribe))
    pre = await engines.preprocess(_RUN, storage.raw_uri(_RUN.video_id))
    return engines, storage, _RUN, pre


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_a_recording_without_audio_skips_transcription(tmp_path: Path) -> None:
    """No audio stream (no mic): no STT call, zero words; the agent writes from the video."""
    storage = _Disk(tmp_path / "obj")
    raw = tmp_path / "silent.mp4"
    await _bin(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
        "color=c=black:s=160x120:r=10:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(raw),
    )  # fmt: skip
    await asyncio.to_thread(storage.seed, storage.raw_uri(_RUN.video_id), raw)

    def never(_audio: Path) -> list[Word]:
        raise AssertionError("a recording without audio must not be transcribed")

    pre = await MediaEngines(storage, _stt(never)).preprocess(_RUN, storage.raw_uri(_RUN.video_id))
    assert pre.words == []
    assert pre.duration == pytest.approx(2, abs=0.3)


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_preprocess_cuts_self_spans_before_the_mezz(tmp_path: Path) -> None:
    """A 6s clip with the first 2s marked drops them, pad included. The stored raw stays whole."""
    storage = _Disk(tmp_path / "obj")
    raw = tmp_path / "raw.mp4"
    await _bin(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=160x120:r=10:d=2",
        "-f", "lavfi", "-i", "color=c=white:s=160x120:r=10:d=4",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=6",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]",
        "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        str(raw),
    )  # fmt: skip
    uri = storage.raw_uri(_RUN.video_id)
    await asyncio.to_thread(storage.seed, uri, raw)

    def words(path: Path) -> list[Word]:
        assert path.name == "audio.mp3"
        return [Word(w="kept", start=0.4, end=0.8)]

    pre = await MediaEngines(storage, _stt(words)).preprocess(_RUN, uri, self_spans=[[0, 2]])
    assert pre.duration == pytest.approx(3.8, abs=0.4)
    assert pre.words == [Word(w="kept", start=0.4, end=0.8)]
    assert pre.words[-1].end <= pre.duration
    assert pre.keyframes[0].t == pytest.approx(0, abs=0.05)
    assert all(0 <= frame.t <= pre.duration + 0.05 for frame in pre.keyframes)
    assert await _level(storage._local(pre.mezz_uri), 0.2) > 200  # the kept picture, not the black opener
    assert (await media.probe(storage._local(uri))).duration == pytest.approx(6, abs=0.3)


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_live_preprocess_uses_whisper_words_and_compressed_audio(tmp_path: Path) -> None:
    storage = _Disk(tmp_path / "objects")
    raw = tmp_path / "raw.mp4"
    await _clip(raw)
    storage.seed(storage.raw_uri(_RUN.video_id), raw)
    seen: list[httpx.Request] = []

    def recorded(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "words": [
                    {"word": "first", "start": 0.19, "end": 0.44},
                    {"word": "second", "start": 2.13, "end": 2.57},
                ]
            },
        )

    settings = Settings(database_url_api="postgresql://app_api@localhost/avc", jwt_secret=SecretStr("k" * 16))
    rows: list[CallLog] = []
    bundle = build(settings, transport=httpx.MockTransport(recorded), recorder=rows.append)
    pre = await MediaEngines(storage, bundle).preprocess(_RUN, storage.raw_uri(_RUN.video_id))

    assert pre.words == [Word(w="first", start=0.19, end=0.44), Word(w="second", start=2.13, end=2.57)]
    assert pre.duration == pytest.approx(4, abs=0.2)
    assert len(seen) == 1
    assert [(row.stage, row.run_id, row.ok) for row in rows] == [("transcribe", str(_RUN.id), True)]
    assert seen[0].url.path == "/v1/audio/transcriptions"
    assert b'filename="audio.mp3"' in seen[0].content
    assert b"Content-Type: audio/mpeg" in seen[0].content
    assert len(seen[0].content) < 25_000  # 24kbit/s vs the full uncompressed WAV
    assert storage._local(pre.audio_uri).suffix == ".wav"


async def test_fixture_preprocess_keeps_canned_words() -> None:
    pre = await FixtureEngines(_Seed()).preprocess(_RUN, "gs://b/raw.webm")
    assert pre.words[0].w != "word"
    assert pre.words


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_preprocess_transcodes_frames_and_replaces_the_poster(
    preprocessed: tuple[MediaEngines, _Disk, RunRef, PreprocessResult],
) -> None:
    _engines, storage, run, pre = preprocessed
    assert pre.duration == pytest.approx(4, abs=0.2)
    assert pre.fps == pytest.approx(10, abs=0.05)
    assert (pre.width, pre.height) == (160, 120)
    assert pre.words == _SCRIPTED_WORDS
    assert pre.segments[0].start == 0
    assert pre.segments[-1].end == pytest.approx(pre.duration)
    assert max(frame.diff for frame in pre.keyframes) > 0.3
    assert 3 <= len(pre.keyframes) <= 12
    mezz = await media.probe(storage._local(pre.mezz_uri))
    assert mezz.codec == "h264"
    assert mezz.fps == pytest.approx(pre.fps, rel=0.01)
    wav_size = await asyncio.to_thread(_size, storage._local(pre.audio_uri))
    assert 100_000 < wav_size < 200_000
    assert pre.peaks_uri is not None
    assert pre.peaks_uri == storage.peaks_uri(run.id)
    peak_data = json.loads(storage._local(pre.peaks_uri).read_text())
    assert peak_data["rate"] == 50 and len(peak_data["peaks"]) == 200
    assert storage.uploads.index(pre.peaks_uri) > storage.uploads.index(pre.audio_uri)
    poster = storage._local(storage.poster_uri(run.video_id))
    assert await asyncio.to_thread(_magic, poster) == b"\xff\xd8"
    for frame in pre.keyframes:
        assert await asyncio.to_thread(_size, storage._local(frame.uri)) > 100


async def test_preprocess_uploads_peaks_before_returning_the_uri(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    storage = _Disk(tmp_path / "objects")
    raw = tmp_path / "raw.webm"
    raw.write_bytes(b"raw")
    storage.seed(storage.raw_uri(_RUN.video_id), raw)
    frame_path = tmp_path / "frame.jpg"
    frame_path.write_bytes(b"jpeg")

    async def probe(_path: Path) -> Probe:
        return Probe(duration=2, fps=30, rate="30/1", width=160, height=120, has_audio=True)

    async def transcode(_src: Path, mezz: Path, wav: Path, _info: Probe) -> None:
        await asyncio.to_thread(mezz.write_bytes, b"mp4")
        await asyncio.to_thread(_write_sine, wav, duration_s=2)

    async def sample_frames(_mezz: Path, _dest: Path) -> list[media.Sample]:
        return [media.Sample(frame_id="f1", t=0.0, diff=0.5, path=frame_path)]

    async def compress(*args: str) -> None:
        await asyncio.to_thread(Path(args[-1]).write_bytes, b"mp3")

    monkeypatch.setattr(media, "probe", probe)
    monkeypatch.setattr(media, "transcode", transcode)
    monkeypatch.setattr(media, "sample_frames", sample_frames)
    monkeypatch.setattr(media, "_ffmpeg", compress)

    pre = await media.preprocess(
        storage, _RUN, storage.raw_uri(_RUN.video_id), transcribe=_scripted_transcribe
    )
    assert pre.words == _SCRIPTED_WORDS

    assert pre.peaks_uri is not None
    assert pre.peaks_uri == storage.peaks_uri(_RUN.id)
    assert storage._local(pre.peaks_uri).exists()
    assert storage.uploads.index(pre.peaks_uri) > storage.uploads.index(pre.audio_uri)


def _write_sine(path: Path, *, duration_s: int) -> None:
    sample_rate = 16_000
    values = [
        round(0.99 * 32767 * math.sin(2 * math.pi * 440 * index / sample_rate))
        for index in range(sample_rate * duration_s)
    ]
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(b"".join(struct.pack("<h", value) for value in values))


def test_two_second_sine_produces_one_hundred_normalized_peaks(tmp_path: Path) -> None:
    path = tmp_path / "sine.wav"
    _write_sine(path, duration_s=2)

    result = media.waveform_peaks(path)

    assert result["rate"] == 50
    peaks = result["peaks"]
    assert len(peaks) == 100
    assert min(peaks) == pytest.approx(0.99, abs=0.02)


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_render_original_keeps_the_head_when_the_tail_is_dropped(
    preprocessed: tuple[MediaEngines, _Disk, RunRef, PreprocessResult],
) -> None:
    engines, storage, run, pre = preprocessed
    proposal = _blocks(
        duration=pre.duration,
        cuttable=True,
        min_dur=0.3,
        est_dur=pre.duration,
        drops=[(pre.duration / 2, pre.duration)],
    )
    uri = storage.output_uri(run.id, proposal.version)
    poster_uri = storage.output_poster_uri(run.id, proposal.version)
    already = len(storage.uploads)
    assert await engines.render(run, proposal, uri, voice="original", segments=[]) is None
    info = await media.probe(storage._local(uri))
    assert info.duration == pytest.approx(pre.duration / 2, abs=0.45)
    assert await _level(storage._local(uri), info.duration / 2) < 40
    assert storage.uploads[already:] == [uri, poster_uri]
    assert await asyncio.to_thread(_magic, storage._local(poster_uri)) == b"\xff\xd8"


async def _av_step(tmp: Path) -> tuple[Path, Path]:
    """4 s: black and silent for 2 s, then white with a tone. Picture and sound change together."""
    mezz, wav = tmp / "mezz.mp4", tmp / "audio.wav"
    await _bin(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=64x48:r=10:d=2",
        "-f", "lavfi", "-i", "color=c=white:s=64x48:r=10:d=2",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]",
        "-map", "[v]", "-c:v", "libx264", "-r", "10", str(mezz),
    )  # fmt: skip
    await _bin(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=2",
        "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[a]", "-map", "[a]", "-c:a", "pcm_s16le", str(wav),
    )  # fmt: skip
    return mezz, wav


async def _volume_at(path: Path, at: float) -> float:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-v", "info", "-ss", f"{at:.3f}", "-t", "0.2", "-i", str(path),
        "-vn", "-af", "volumedetect", "-f", "null", "-",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _out, err = await proc.communicate()
    match = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB", err.decode(errors="replace"))
    assert match is not None
    return float(match.group(1))


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_original_voice_drop_keeps_picture_and_sound_in_sync(tmp_path: Path) -> None:
    """A drop inside a kept span comes out of both tracks: after it, the tone and the white frame
    still arrive together (the old renderer cut only the audio, so sound ran ahead of picture)."""
    mezz, wav = await _av_step(tmp_path)
    entry = EDLEntry(seg_id="s", src=(0.0, 4.0), action="keep", block_id="b1", reasoning="")
    units = original_units([entry], [Drop(span=(1.0, 1.5), kind="retake", reason="restart")], fps=10)
    out = tmp_path / "out.mp4"
    await media._encode(mezz, {"source": wav}, units, out, 10)
    info = await media.probe(out)
    assert info.duration == pytest.approx(3.5, abs=0.15)
    # Source 2 s (the step) now sits at 1.5 s in the output, for picture and sound alike.
    assert await _level(out, 1.2) < 40 and await _volume_at(out, 1.2) < -60
    assert await _level(out, 1.8) > 180 and await _volume_at(out, 1.8) > -30


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_an_agent_speed_entry_speeds_picture_and_sound_together(tmp_path: Path) -> None:
    mezz, wav = await _av_step(tmp_path)
    entry = EDLEntry(seg_id="s", src=(0.0, 4.0), action="speed", speed=2.0, block_id="b1", reasoning="")
    out = tmp_path / "out.mp4"
    await media._encode(mezz, {"source": wav}, original_units([entry], [], fps=10), out, 10)
    assert (await media.probe(out)).duration == pytest.approx(2.0, abs=0.15)
    # Source 1.0 s and 3.0 s land at 0.5 s and 1.5 s: both tracks ran at double speed.
    assert await _level(out, 0.5) < 40 and await _volume_at(out, 0.5) < -60
    assert await _level(out, 1.5) > 180 and await _volume_at(out, 1.5) > -30


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_render_ai_voice_does_not_speed_the_picture(
    preprocessed: tuple[MediaEngines, _Disk, RunRef, PreprocessResult],
) -> None:
    _engines_stub, storage, run, pre = preprocessed
    proposal = _blocks(duration=pre.duration, cuttable=False, min_dur=pre.duration, est_dur=pre.duration / 2)
    speech = _Clips({"word": (_tone(pre.duration / 2), pre.duration / 2)})
    uri = storage.output_uri(run.id, proposal.version)
    await _engines(storage, speech).render(run, proposal, uri, voice="ai", segments=[])
    info = await media.probe(storage._local(uri))
    assert info.duration == pytest.approx(pre.duration, abs=0.45)
    assert await _level(storage._local(uri), info.duration * 0.8) > 180


def _blocks(
    *,
    duration: float,
    cuttable: bool,
    min_dur: float,
    est_dur: float,
    parts: int = 1,
    drops: list[tuple[float, float]] | None = None,
) -> Proposal:
    step = duration / parts
    segments = [
        Segment(
            seg_id=f"seg_{index + 1:02d}",
            start=index * step,
            end=(index + 1) * step,
            frame_ids=[],
            active=cuttable,
        )
        for index in range(parts)
    ]
    contexts = [
        SegContext(
            seg_id=seg.seg_id,
            label="s",
            reasoning="",
            cuttable=cuttable,
            min_dur=min_dur if parts == 1 else min(min_dur, step),
            max_dur=seg.end - seg.start,
            max_speed=2,
            by="code",
        )
        for seg in segments
    ]
    entries = [
        EDLEntry(
            seg_id=seg.seg_id,
            src=(seg.start, seg.end),
            action="keep",
            speed=1,
            freeze_s=0,
            block_id="b1",
            reasoning="",
        )
        for seg in segments
    ]
    block = ScriptBlock(
        block_id="b1",
        text="word",
        seg_ids=[seg.seg_id for seg in segments],
        source_span=(0.0, duration),
        target_min=min_dur,
        target_max=duration,
        est_dur=est_dur,
    )
    return Proposal(
        run_id=str(_RUN.id),
        version=1,
        source="agent",
        script=Script(blocks=[block]),
        edit_plan=EditPlan(entries=entries),
        seg_contexts=contexts,
        transcript_ctx=TranscriptContext(
            steps=[],
            key_terms=[],
            drops=[Drop(span=span, kind="filler", reason="um") for span in drops or []],
        ),
        checks=[],
        flags=[],
    )


def _two_blocks() -> Proposal:
    base = _blocks(duration=4, cuttable=True, min_dur=0.3, est_dur=2, parts=2)
    first, second = base.edit_plan.entries
    sample = base.script.blocks[0]
    return base.model_copy(
        update={
            "script": Script(
                blocks=[
                    sample.model_copy(update={"block_id": "b1", "text": "alpha", "seg_ids": ["seg_01"]}),
                    sample.model_copy(update={"block_id": "b2", "text": "beta", "seg_ids": ["seg_02"]}),
                ]
            ),
            "edit_plan": EditPlan(
                entries=[
                    first.model_copy(update={"block_id": "b1"}),
                    second.model_copy(update={"block_id": "b2"}),
                ]
            ),
        }
    )


class _Mem(GcsStorage):
    def __init__(self) -> None:
        super().__init__(bucket="b", emulator_host="localhost:9")
        self.objects: dict[str, bytes] = {}
        self.uploads: list[str] = []

    async def download_to(self, uri: str, path: str | PathLike[str]) -> None:
        payload = self.objects[uri]
        await asyncio.to_thread(Path(path).write_bytes, payload)

    async def upload_file(self, uri: str, path: str | PathLike[str], content_type: str) -> None:
        del content_type
        payload = await asyncio.to_thread(Path(path).read_bytes)
        self.objects[uri] = payload
        self.uploads.append(uri)

    async def put(self, uri: str, data: bytes, content_type: str) -> None:
        del content_type
        self.objects[uri] = data
        self.uploads.append(uri)

    async def exists(self, uri: str) -> bool:
        return uri in self.objects

    def download_bytes(self, uri: str) -> bytes:
        return self.objects[uri]

    def exists_sync(self, uri: str) -> bool:
        return uri in self.objects

    def put_bytes(self, uri: str, data: bytes, content_type: str) -> None:
        del content_type
        self.objects[uri] = data
        self.uploads.append(uri)


def _quiet_render(monkeypatch: pytest.MonkeyPatch, seen: dict[str, Any]) -> None:
    async def encode(mezz: Path, audio: dict[str, Path], units: list[Any], out: Path, fps: float) -> None:
        del mezz, fps
        seen["units"] = units
        seen["audio"] = sorted(audio)
        await asyncio.to_thread(out.write_bytes, b"mp4")

    async def fake_probe(path: Path) -> Probe:
        del path
        return Probe(duration=4, fps=100, rate="100/1", width=16, height=16, has_audio=True)

    async def poster(video: Path, dest: Path) -> None:
        del video
        await asyncio.to_thread(dest.write_bytes, b"\xff\xd8")

    monkeypatch.setattr(media, "_encode", encode)
    monkeypatch.setattr(media, "_poster", poster)
    monkeypatch.setattr(media, "probe", fake_probe)


class _Clips:
    def __init__(self, clips: dict[str, tuple[bytes, float]]) -> None:
        self.clips = clips
        self.texts: list[str] = []
        self.voice_id: str | None = None
        self.stage: str | None = None

    def synthesize(self, call: Any, text: str, voice_id: str) -> Clip:
        self.texts.append(text)
        self.voice_id = voice_id
        self.stage = call.stage
        wav, duration = self.clips[text]
        return Clip(audio=wav, duration_s=duration)


class _Fails:
    def __init__(self, *, times: int, retryable: bool, then: tuple[bytes, float] | None = None) -> None:
        self.times = times
        self.retryable = retryable
        self.then = then
        self.calls = 0

    def synthesize(self, call: Any, text: str, voice_id: str) -> Clip:
        del call, text, voice_id
        self.calls += 1
        if self.calls <= self.times:
            raise ProviderError("busy", retryable=self.retryable)
        assert self.then is not None
        wav, duration = self.then
        return Clip(audio=wav, duration_s=duration)


def _engines(storage: GcsStorage, bundle: object) -> MediaEngines:
    return MediaEngines(storage, bundle=cast(Providers, bundle))


async def test_ai_render_without_a_speaker_is_a_terminal_error() -> None:
    """No speech provider means a loud terminal error, never a silent narration track."""
    storage = _Mem()
    proposal = _two_blocks()
    uri = storage.output_uri(_RUN.id, proposal.version)
    with pytest.raises(ProviderError, match="speaker is not configured") as raised:
        await MediaEngines(storage).render(_RUN, proposal, uri, voice="ai", segments=[])
    assert raised.value.retryable is False
    assert uri not in storage.objects


async def test_ai_render_speaks_in_the_runs_chosen_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet_render(monkeypatch, {})
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    speech = _Clips({"alpha": (b"wav-alpha", 0.4), "beta": (b"wav-beta", 1.25)})
    proposal = _two_blocks()
    uri = storage.output_uri(_RUN.id, proposal.version)
    await _engines(storage, speech).render(_RUN, proposal, uri, voice="ai", voice_id="sage", segments=[])
    assert speech.voice_id == "sage"


async def test_ai_render_writes_each_block_and_fits_its_duration(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    _quiet_render(monkeypatch, seen)
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    speech = _Clips({"alpha": (b"wav-alpha", 0.4), "beta": (b"wav-beta", 1.25)})
    proposal = _two_blocks()
    uri = storage.output_uri(_RUN.id, proposal.version)
    await _engines(storage, speech).render(_RUN, proposal, uri, voice="ai", segments=[])
    b1 = media.clip_uri(storage, _RUN.id, "coral", "alpha")
    b2 = media.clip_uri(storage, _RUN.id, "coral", "beta")
    assert speech.texts == ["alpha", "beta"]
    assert speech.stage == "voice"
    assert speech.voice_id == ""
    assert storage.objects[b1] == b"wav-alpha"
    assert storage.objects[b2] == b"wav-beta"
    assert storage.uploads.index(b1) < storage.uploads.index(uri)
    assert storage.uploads.index(b2) < storage.uploads.index(uri)
    assert [(u.block_id, [p.src for p in u.pieces]) for u in seen["units"]] == [
        ("b1", [(0.0, 0.4)]),
        ("b2", [(2.0, 3.25)]),
    ]
    assert seen["audio"] == ["b1", "b2"]


async def test_retryable_speech_error_is_tried_three_times() -> None:
    speech = _Fails(times=3, retryable=True)
    storage = _Mem()
    proposal = _blocks(duration=4, cuttable=True, min_dur=0.3, est_dur=2)
    with pytest.raises(ProviderError, match="busy"):
        await _engines(storage, speech).render(
            _RUN, proposal, storage.output_uri(_RUN.id, 1), voice="ai", segments=[]
        )
    assert speech.calls == 3
    assert storage.uploads == []


async def test_speech_recovers_on_the_third_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet_render(monkeypatch, {})
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    speech = _Fails(times=2, retryable=True, then=(b"wav-ok", 0.5))
    proposal = _blocks(duration=4, cuttable=True, min_dur=0.3, est_dur=2)
    uri = storage.output_uri(_RUN.id, proposal.version)
    await _engines(storage, speech).render(_RUN, proposal, uri, voice="ai", segments=[])
    assert speech.calls == 3
    voice = media.clip_uri(storage, _RUN.id, "coral", proposal.script.blocks[0].text)
    assert storage.objects[voice] == b"wav-ok"
    assert storage.uploads.index(voice) < storage.uploads.index(uri)


async def test_terminal_speech_error_is_not_retried() -> None:
    speech = _Fails(times=1, retryable=False)
    storage = _Mem()
    proposal = _blocks(duration=4, cuttable=True, min_dur=0.3, est_dur=2)
    with pytest.raises(ProviderError, match="busy"):
        await _engines(storage, speech).render(
            _RUN, proposal, storage.output_uri(_RUN.id, 1), voice="ai", segments=[]
        )
    assert speech.calls == 1
    assert storage.uploads == []


async def test_original_voice_pairs_picture_and_sound_and_does_not_speak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    _quiet_render(monkeypatch, seen)
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    storage.objects[storage.audio_uri(_RUN.id)] = b"audio"
    speech = _Fails(times=1, retryable=False)
    proposal = _blocks(duration=4, cuttable=True, min_dur=0.3, est_dur=4, drops=[(1.0, 2.0)])
    uri = storage.output_uri(_RUN.id, proposal.version)
    await _engines(storage, speech).render(_RUN, proposal, uri, voice="original", segments=[])
    assert speech.calls == 0
    assert _spans(seen["units"]) == [("source", [(0.0, 1.0)]), ("source", [(2.0, 4.0)])]
    assert seen["audio"] == ["source"]
    assert not any("/voice/" in item for item in storage.uploads)
    assert uri in storage.uploads


def _tone(seconds: float) -> bytes:
    buf = io.BytesIO()
    rate = 16000
    count = int(rate * seconds)
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for index in range(count):
            sample = int(12000 * math.sin(2 * math.pi * 440 * index / rate))
            frames += sample.to_bytes(2, "little", signed=True)
        handle.writeframes(frames)
    return buf.getvalue()


async def _mean_volume(path: Path) -> float:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-i",
        str(path),
        "-af",
        "volumedetect",
        "-f",
        "null",
        "-",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _out, err = await proc.communicate()
    text = err.decode(errors="replace")
    assert proc.returncode == 0, text[-500:]
    match = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB", text)
    assert match is not None, text[-500:]
    return float(match.group(1))


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_ai_voice_muxes_the_spoken_clip(
    preprocessed: tuple[MediaEngines, _Disk, RunRef, PreprocessResult],
) -> None:
    _engines_stub, storage, run, pre = preprocessed
    tone = _tone(0.5)
    speech = _Clips({"word": (tone, 0.5)})
    proposal = _blocks(duration=pre.duration, cuttable=True, min_dur=0.3, est_dur=pre.duration)
    uri = storage.output_uri(run.id, proposal.version)
    await _engines(storage, speech).render(run, proposal, uri, voice="ai", segments=[])
    info = await media.probe(storage._local(uri))
    assert info.duration == pytest.approx(0.5, abs=0.35)
    assert await _mean_volume(storage._local(uri)) > -30
    voice_uri = next(item for item in storage.uploads if "/voice/" in item and item.endswith(".wav"))
    assert storage.uploads.index(voice_uri) < storage.uploads.index(uri)
    assert await asyncio.to_thread(storage._local(voice_uri).read_bytes) == tone


def test_clip_key_hashes_the_resolved_voice_and_the_line() -> None:
    storage = _Mem()
    key = media.clip_uri(storage, _RUN.id, "coral", "alpha")
    digest = hashlib.sha256(b"coral\nblock\nalpha").hexdigest()
    assert key == f"gs://b/runs/{_RUN.id}/voice/block-{digest}.wav"
    assert media.clip_uri(storage, _RUN.id, "sage", "alpha") != key


async def test_voice_writes_one_clip_per_block_and_only_new_lines_on_a_new_version() -> None:
    """Acceptance 1: content-addressed clips; a version with one changed block makes one new clip."""
    storage = _Mem()
    speech = _Clips({"alpha": (b"wav-alpha", 0.4), "beta": (b"wav-beta", 1.25), "gamma": (b"wav-g", 0.9)})
    v1 = _two_blocks()
    await _engines(storage, speech).voice(_RUN, v1)
    wavs = sorted(uri for uri in storage.objects if uri.endswith(".wav"))
    assert len(wavs) == 2
    assert json.loads(storage.objects[wavs[0].removesuffix(".wav") + ".json"])["duration_s"] in (0.4, 1.25)
    blocks = v1.script.blocks
    v2 = v1.model_copy(
        update={
            "version": 2,
            "script": v1.script.model_copy(
                update={"blocks": [blocks[0], blocks[1].model_copy(update={"text": "gamma"})]}
            ),
        }
    )
    await _engines(storage, speech).voice(_RUN, v2)
    assert speech.texts == ["alpha", "beta", "gamma"]
    assert len([uri for uri in storage.objects if uri.endswith(".wav")]) == 3


def test_speak_block_stores_the_wav_and_reuses_it() -> None:
    storage = _Mem()
    calls: list[str] = []

    def speaker(text: str) -> tuple[bytes, float]:
        calls.append(text)
        return b"RIFFwav", 1.25

    first = media.speak_block(storage, _RUN.id, "coral", speaker, "Hello")
    second = media.speak_block(storage, _RUN.id, "coral", speaker, "Hello")
    uri = media.clip_uri(storage, _RUN.id, "coral", "Hello")
    assert (first, second, calls) == (1.25, 1.25, ["Hello"])
    assert storage.objects[uri] == b"RIFFwav"
    assert json.loads(storage.objects[uri.removesuffix(".wav") + ".json"])["duration_s"] == 1.25


async def test_render_reuses_existing_clips_without_calling_tts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Acceptance 2: clips made at review are reused by render; the fake speaker is never called."""
    seen: dict[str, Any] = {}
    _quiet_render(monkeypatch, seen)
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    proposal = _two_blocks()
    await _engines(storage, _Clips({"alpha": (b"wav-alpha", 0.4), "beta": (b"wav-beta", 1.25)})).voice(
        _RUN, proposal
    )
    speech = _Clips({})
    await _engines(storage, speech).render(
        _RUN, proposal, storage.output_uri(_RUN.id, 1), voice="ai", segments=[]
    )
    assert speech.texts == []
    assert [(u.block_id, [p.src for p in u.pieces]) for u in seen["units"]] == [
        ("b1", [(0.0, 0.4)]),
        ("b2", [(2.0, 3.25)]),
    ]
