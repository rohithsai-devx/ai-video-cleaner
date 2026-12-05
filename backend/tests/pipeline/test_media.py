"""ffmpeg preprocess: probe, duration guard, self spans, mezz, frames and peaks. Needs ffmpeg or skips."""

import asyncio
import json
import math
import shutil
import struct
import wave
from os import PathLike, fspath
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr

from app.contracts.pipeline import PreprocessResult, Word
from app.pipeline import media
from app.pipeline.media import Probe, RecordingTooLong, Transcriber, _scene_scores, guard_duration
from app.providers.bundle import Call, CallLog, Providers, build
from app.providers.errors import ProviderError
from app.shared import ffmpeg
from app.shared.config import MAX_RECORDING_SECONDS, Settings
from app.shared.ffmpeg import _duration
from app.shared.storage import GcsStorage

_FFMPEG_MISSING = shutil.which("ffmpeg") is None
_WORKSPACE_ID = UUID("00000000-0000-4000-8000-000000000002")
_VIDEO_ID = UUID("00000000-0000-4000-8000-000000000003")
_RAW = "gs://b/videos/x/raw.webm"


def _via(bundle: Providers) -> Transcriber:
    """The transcriber a worker builds from the provider bundle."""

    def transcribe(path: Path) -> list[Word]:
        call = Call(workspace_id=str(_WORKSPACE_ID), video_id=str(_VIDEO_ID), stage="transcribe")
        return bundle.transcribe(call, str(path))

    return transcribe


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
    vid = UUID("00000000-0000-4000-8000-000000000010")
    assert storage.mezz_uri(vid) == f"gs://b/videos/{vid}/pre/mezz.mp4"
    assert storage.audio_uri(vid) == f"gs://b/videos/{vid}/pre/audio.wav"
    assert storage.peaks_uri(vid) == f"gs://b/videos/{vid}/pre/audio-peaks.json"
    assert storage.frame_uri(vid, "f0001") == f"gs://b/videos/{vid}/pre/frames/f0001.jpg"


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
    uri = storage.mezz_uri("video-1")
    await storage.upload_file(uri, src, "video/mp4")
    dst = tmp_path / "out.mp4"
    await storage.download_to(uri, dst)
    assert seen["key"] == "videos/video-1/pre/mezz.mp4"
    assert seen["upload"] == (str(src), "video/mp4")
    assert seen["download"] == str(dst)
    assert await asyncio.to_thread(_read, dst) == payload
    with pytest.raises(ValueError):
        await storage.download_to("gs://other/x", dst)
    with pytest.raises(ValueError):
        await storage.upload_file("gs://other/x", src, "video/mp4")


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
        await media.preprocess(_Seed(), _VIDEO_ID, _RAW, transcribe=_via(bundle))
    assert raised.value.duration == 901


async def test_preprocess_requires_a_transcriber() -> None:
    with pytest.raises(ProviderError, match="transcriber is not configured") as raised:
        await media.preprocess(_Seed(), _VIDEO_ID, _RAW)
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
        await media.preprocess(
            _Seed(), _VIDEO_ID, _RAW, transcribe=lambda _path: [Word(w="hello", start=0, end=0.5)]
        )


async def test_duration_prefers_the_header_and_never_scans_packets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("packet scan ran")

    monkeypatch.setattr(ffmpeg, "_exec", fail)
    assert await _duration(Path("raw"), {"format": {"duration": "12.5"}}, {"duration": None}) == 12.5
    assert await _duration(Path("raw"), {}, {"duration": "11"}) == 11


async def test_duration_falls_back_to_the_last_video_packet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[object, ...]] = []

    async def scan(*args: object, **_kwargs: object) -> bytes:
        calls.append(args)
        return b"0.000000\n\n0.500000\n2.000000\n"

    monkeypatch.setattr(ffmpeg, "_exec", scan)
    assert await _duration(Path("raw"), {}, {"duration": None}) == 2.0
    assert len(calls) == 1 and "packet=pts_time" in calls[0]

    async def empty(*_args: object, **_kwargs: object) -> bytes:
        return b""

    monkeypatch.setattr(ffmpeg, "_exec", empty)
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


def _scripted_transcribe(path: Path) -> list[Word]:
    assert path.name == "audio.mp3"
    assert path.is_file()
    return _SCRIPTED_WORDS


@pytest.fixture
async def preprocessed(tmp_path: Path) -> tuple[_Disk, PreprocessResult]:
    storage = _Disk(tmp_path / "obj")
    raw = tmp_path / "raw.mp4"
    await _clip(raw)
    await asyncio.to_thread(storage.seed, storage.raw_uri(_VIDEO_ID), raw)
    pre = await media.preprocess(
        storage, _VIDEO_ID, storage.raw_uri(_VIDEO_ID), transcribe=_scripted_transcribe
    )
    return storage, pre


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_a_recording_without_audio_skips_transcription(tmp_path: Path) -> None:
    """No audio stream (no mic): no STT call, zero words; the agent writes from the video."""
    storage = _Disk(tmp_path / "obj")
    raw = tmp_path / "silent.mp4"
    await _bin(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
        "color=c=black:s=160x120:r=10:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(raw),
    )  # fmt: skip
    await asyncio.to_thread(storage.seed, storage.raw_uri(_VIDEO_ID), raw)

    def never(_audio: Path) -> list[Word]:
        raise AssertionError("a recording without audio must not be transcribed")

    pre = await media.preprocess(storage, _VIDEO_ID, storage.raw_uri(_VIDEO_ID), transcribe=never)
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
    uri = storage.raw_uri(_VIDEO_ID)
    await asyncio.to_thread(storage.seed, uri, raw)

    def words(path: Path) -> list[Word]:
        assert path.name == "audio.mp3"
        return [Word(w="kept", start=0.4, end=0.8)]

    pre = await media.preprocess(storage, _VIDEO_ID, uri, transcribe=words, self_spans=[[0, 2]])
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
    storage.seed(storage.raw_uri(_VIDEO_ID), raw)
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
    pre = await media.preprocess(storage, _VIDEO_ID, storage.raw_uri(_VIDEO_ID), transcribe=_via(bundle))

    assert pre.words == [Word(w="first", start=0.19, end=0.44), Word(w="second", start=2.13, end=2.57)]
    assert pre.duration == pytest.approx(4, abs=0.2)
    assert len(seen) == 1
    assert [(row.stage, row.video_id, row.ok) for row in rows] == [("transcribe", str(_VIDEO_ID), True)]
    assert seen[0].url.path == "/v1/audio/transcriptions"
    assert b'filename="audio.mp3"' in seen[0].content
    assert b"Content-Type: audio/mpeg" in seen[0].content
    assert len(seen[0].content) < 25_000  # 24kbit/s vs the full uncompressed WAV
    assert storage._local(pre.audio_uri).suffix == ".wav"


@pytest.mark.skipif(_FFMPEG_MISSING, reason="ffmpeg is not on PATH")
async def test_preprocess_transcodes_frames_and_replaces_the_poster(
    preprocessed: tuple[_Disk, PreprocessResult],
) -> None:
    storage, pre = preprocessed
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
    assert pre.peaks_uri == storage.peaks_uri(_VIDEO_ID)
    peak_data = json.loads(storage._local(pre.peaks_uri).read_text())
    assert peak_data["rate"] == 50 and len(peak_data["peaks"]) == 200
    assert storage.uploads.index(pre.peaks_uri) > storage.uploads.index(pre.audio_uri)
    poster = storage._local(storage.poster_uri(_VIDEO_ID))
    assert await asyncio.to_thread(_magic, poster) == b"\xff\xd8"
    for frame in pre.keyframes:
        assert await asyncio.to_thread(_size, storage._local(frame.uri)) > 100


async def test_preprocess_uploads_peaks_before_returning_the_uri(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    storage = _Disk(tmp_path / "objects")
    raw = tmp_path / "raw.webm"
    raw.write_bytes(b"raw")
    storage.seed(storage.raw_uri(_VIDEO_ID), raw)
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

    raw_uri = storage.raw_uri(_VIDEO_ID)
    pre = await media.preprocess(storage, _VIDEO_ID, raw_uri, transcribe=_scripted_transcribe)
    assert pre.words == _SCRIPTED_WORDS

    assert pre.peaks_uri is not None
    assert pre.peaks_uri == storage.peaks_uri(_VIDEO_ID)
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
