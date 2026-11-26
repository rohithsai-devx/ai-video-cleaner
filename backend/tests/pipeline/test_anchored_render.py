"""Line-anchored narration in preprocess, voice and render (spec B0, B2, B4, B6).

Each line of an anchored block is its own clip (trailing pause trimmed), placed so it starts just
after the moment it describes. With ``anchored_narration`` off, or for a block with no lines, AI
voice renders exactly as before.
"""

import asyncio
import io
import json
import math
import re
import shutil
import wave
from pathlib import Path
from typing import Any

import pytest

from app.contracts.pipeline import Line, Proposal, ScriptBlock
from app.pipeline import media
from app.pipeline.media import plan_render
from app.runs import voice_clips
from app.runs.anchoring import LEAD_S
from app.runs.timeline import Piece, Unit
from app.shared.config import get_settings

from .test_media import (
    _RUN,
    _blocks,
    _Clips,
    _Disk,
    _engines,
    _level,
    _Mem,
    _quiet_render,
    _tone,
    _two_blocks,
)
from .test_media import preprocessed as preprocessed  # noqa: F401 - the fixture


@pytest.fixture(autouse=True)
def _anchored_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests cover the anchored path; it is off by default (config.anchored_narration)."""
    from app.shared.config import get_settings

    monkeypatch.setattr(get_settings(), "anchored_narration", True)


_NO_FFMPEG = shutil.which("ffmpeg") is None


@pytest.fixture
def anchored_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "anchored_narration", False)


def _with_lines(proposal: Proposal, block_id: str, lines: list[Line]) -> Proposal:
    blocks = [
        b.model_copy(update={"text": " ".join(line.text for line in lines), "lines": lines})
        if b.block_id == block_id
        else b
        for b in proposal.script.blocks
    ]
    return proposal.model_copy(update={"script": proposal.script.model_copy(update={"blocks": blocks})})


def _padded_tone(seconds: float, pause: float) -> bytes:
    """A tone followed by digital silence: what this TTS returns (a pause after the last word)."""
    tone = _tone(seconds)
    with wave.open(io.BytesIO(tone)) as handle:
        frames = handle.readframes(handle.getnframes())
        rate = handle.getframerate()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(frames + b"\x00\x00" * int(rate * pause))
    return buf.getvalue()


# ---------- B2: Keyframe.change ----------


def test_gray_changes_is_the_mean_absolute_difference_to_the_previous_frame() -> None:
    black, white, half = bytes([0] * 4), bytes([255] * 4), bytes([0, 0, 255, 255])
    assert media.gray_changes(black + white + white + half, 2, 2) == [0.0, 1.0, 0.0, 0.5]
    assert media.gray_changes(b"", 2, 2) == []
    assert media.gray_height(1920, 1080) == 36 and media.gray_height(160, 120) == 48


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
async def test_preprocess_measures_each_sampled_frames_change(preprocessed: Any) -> None:  # noqa: F811
    _engines_stub, _storage, _run, pre = preprocessed
    changes = [k.change for k in pre.keyframes]
    assert all(c is not None for c in changes)
    assert changes[0] == 0.0
    # the clip is 2 s black then 2 s white: one sample jumps by ~1, the rest barely move
    big = [k.t for k in pre.keyframes if (k.change or 0.0) > 0.5]
    assert len(big) == 1 and big[0] == pytest.approx(2.0, abs=0.15)


# ---------- B4: one trimmed clip per line ----------


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
def test_trim_tail_keeps_tail_s_of_the_pause_after_the_last_word() -> None:
    trimmed, seconds = media.trim_tail(_padded_tone(1.0, 1.0))
    assert seconds == pytest.approx(1.0 + media.TAIL_S, abs=0.05)
    assert media.wav_seconds(trimmed) == pytest.approx(seconds)
    # a clip with no pause is left as it is
    tone = _tone(0.8)
    assert media.trim_tail(tone)[1] == pytest.approx(0.8, abs=0.02)


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
def test_speak_line_stores_a_trimmed_clip_under_its_own_key() -> None:
    storage = _Mem()
    calls: list[str] = []

    def speaker(text: str) -> tuple[bytes, float]:
        calls.append(text)
        return _padded_tone(0.5, 1.0), 1.5

    first = media.speak_line(storage, _RUN.id, "coral", speaker, "alpha")
    again = media.speak_line(storage, _RUN.id, "coral", speaker, "alpha")
    uri = voice_clips.line_clip_uri(storage, _RUN.id, "coral", "alpha")
    assert calls == ["alpha"] and first == again == pytest.approx(0.5 + media.TAIL_S, abs=0.05)
    assert uri != voice_clips.clip_uri(storage, _RUN.id, "coral", "alpha")  # not the block's clip
    assert json.loads(storage.objects[uri.removesuffix(".wav") + ".json"])["duration_s"] == first


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
async def test_voice_makes_one_clip_per_line_and_none_for_the_anchored_block() -> None:
    storage = _Mem()
    lines = [Line(text="Open it.", event_t=0.0), Line(text="Then save.", event_t=1.0)]
    proposal = _with_lines(_two_blocks(), "b1", lines)
    speech = _Clips(
        {"Open it.": (_tone(0.4), 0.4), "Then save.": (_tone(0.3), 0.3), "beta": (_tone(0.5), 0.5)}
    )
    await _engines(storage, speech).voice(_RUN, proposal)
    assert speech.texts == ["Open it.", "Then save.", "beta"]
    found = await voice_clips.existing_clips(storage, _RUN.id, proposal, "coral")
    assert sorted(found) == ["b1#0", "b1#1", "b2"]
    assert all(ref is not None for ref in found.values())


async def test_anchored_off_voices_and_renders_exactly_as_before(
    monkeypatch: pytest.MonkeyPatch,
    anchored_off: None,
) -> None:
    """B0: with the switch off, a proposal that has lines voices one clip per block and renders
    today's units, the same as the proposal without lines."""
    seen: dict[str, Any] = {}
    _quiet_render(monkeypatch, seen)
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    plain = _two_blocks()
    lined = _with_lines(plain, "b1", [Line(text="alpha", event_t=0.0)])
    assert lined.script.blocks[0].text == plain.script.blocks[0].text
    speech = _Clips({"alpha": (b"wav-alpha", 0.4), "beta": (b"wav-beta", 1.25)})
    await _engines(storage, speech).render(
        _RUN, lined, storage.output_uri(_RUN.id, 1), voice="ai", segments=[]
    )
    assert speech.texts == ["alpha", "beta"]
    assert seen["audio"] == ["b1", "b2"]
    assert [(u.block_id, u.line, u.audio_offset) for u in seen["units"]] == [
        ("b1", None, 0.0),
        ("b2", None, 0.0),
    ]
    want = plan_render(plain, voice="ai", fps=100, segments=[], clip_seconds={"b1": 0.4, "b2": 1.25})
    assert seen["units"] == want


async def test_a_proposal_without_lines_renders_exactly_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """Old proposals have no lines: anchored on, the same clips and units as before."""
    seen: dict[str, Any] = {}
    _quiet_render(monkeypatch, seen)
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    proposal = _two_blocks()
    assert get_settings().anchored_narration
    speech = _Clips({"alpha": (b"wav-alpha", 0.4), "beta": (b"wav-beta", 1.25)})
    await _engines(storage, speech).render(
        _RUN, proposal, storage.output_uri(_RUN.id, 1), voice="ai", segments=[]
    )
    assert seen["audio"] == ["b1", "b2"]
    assert [(u.block_id, [p.src for p in u.pieces], u.line) for u in seen["units"]] == [
        ("b1", [(0.0, 0.4)], None),
        ("b2", [(2.0, 3.25)], None),
    ]


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
async def test_render_plays_one_unit_per_line_and_falls_back_to_the_block_clip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    _quiet_render(monkeypatch, seen)
    storage = _Mem()
    storage.objects[storage.mezz_uri(_RUN.id)] = b"mezz"
    lines = [Line(text="Open it.", event_t=0.0), Line(text="Then save.", event_t=1.0)]
    proposal = _with_lines(_two_blocks(), "b1", lines)
    speech = _Clips(
        {"Open it.": (_tone(0.4), 0.4), "Then save.": (_tone(0.3), 0.3), "beta": (_tone(0.5), 0.5)}
    )
    await _engines(storage, speech).render(
        _RUN, proposal, storage.output_uri(_RUN.id, 1), voice="ai", segments=[]
    )
    assert seen["audio"] == ["b1#0", "b1#1", "b2"]
    keys = [(u.audio_key, u.audio_offset) for u in seen["units"] if u.audio == "clip"]
    assert keys == [("b1#0", LEAD_S), ("b1#1", LEAD_S), ("b2", 0.0)]
    # a moment outside the block's kept picture: the block cannot be placed, so render makes and
    # plays its one clip instead
    seen.clear()
    broken = _with_lines(
        _two_blocks(), "b1", [Line(text="Open it.", event_t=0.0), Line(text="Late.", event_t=3.0)]
    )
    speech = _Clips(
        {"Late.": (_tone(0.3), 0.3), "Open it. Late.": (_tone(0.9), 0.9), "beta": (_tone(0.5), 0.5)}
    )
    await _engines(storage, speech).render(
        _RUN, broken, storage.output_uri(_RUN.id, 2), voice="ai", segments=[]
    )
    assert "Open it. Late." in speech.texts
    assert [u.audio_key for u in seen["units"] if u.audio == "clip"] == ["b1", "b2"]


def test_the_graph_delays_a_line_clip_by_its_lead_in() -> None:
    units = [
        Unit([Piece((0.0, 2.0))], "clip", "b1", line=0, audio_offset=0.3),
        Unit([Piece((2.0, 3.0))], "clip", "b2"),
    ]
    graph = media._graph(units, {"b1#0": 1, "b2": 2}, 30.0)
    assert "[1:a]asetpts=PTS-STARTPTS,adelay=300:all=1," in graph
    assert "[2:a]asetpts=PTS-STARTPTS,aformat" in graph


# ---------- B6: a proposal with lines renders each line just after its moment ----------


async def _onsets(path: Path) -> list[float]:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "silencedetect=n=-45dB:d=0.15",
        "-f", "null", "-", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _out, err = await proc.communicate()
    text = err.decode(errors="replace")
    assert proc.returncode == 0, text[-500:]
    return [float(m) for m in re.findall(r"silence_end: (-?\d+(?:\.\d+)?)", text)]


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
async def test_each_rendered_line_starts_within_a_second_after_its_moment(preprocessed: Any) -> None:  # noqa: F811
    """Integration: preprocess a real clip (2 s black, then white), render a block of two lines whose
    second moment is the cut to white; each line's audio starts within 1 s after its moment."""
    _engines_stub, storage, run, pre = preprocessed
    assert isinstance(storage, _Disk)
    base = _blocks(duration=pre.duration, cuttable=False, min_dur=pre.duration, est_dur=2.0)
    lines = [Line(text="It starts black.", event_t=0.0), Line(text="Now it is white.", event_t=2.0)]
    block = base.script.blocks[0]
    proposal = base.model_copy(
        update={
            "script": base.script.model_copy(
                update={
                    "blocks": [
                        ScriptBlock.model_validate(
                            {
                                **block.model_dump(),
                                "text": " ".join(line.text for line in lines),
                                "lines": lines,
                            }
                        )
                    ]
                }
            )
        }
    )
    speech = _Clips({line.text: (_padded_tone(1.0, 0.8), 1.8) for line in lines})
    uri = storage.output_uri(run.id, proposal.version)
    await _engines(storage, speech).render(run, proposal, uri, voice="ai", segments=pre.segments)
    out = storage._local(uri)
    # the moment of line 2 (the cut to white) plays at 2 s of output: nothing before it was slowed
    assert await _level(out, 1.8) < 60 and await _level(out, 2.2) > 180
    moments_out = [0.0, 2.0]
    onsets = await _onsets(out)
    assert len(onsets) >= 2
    for moment, onset in zip(moments_out, onsets[:2], strict=True):
        assert moment <= onset <= moment + 1.0, (moment, onset)
    assert onsets[0] == pytest.approx(LEAD_S, abs=0.1) and onsets[1] == pytest.approx(2.0 + LEAD_S, abs=0.1)
    assert math.isclose((await media.probe(out)).duration, pre.duration, abs_tol=0.3)
