"""Block clips are tail-trimmed on every path (R2) and empty narration never reaches TTS (R3)."""

import hashlib
import json
import shutil

import pytest

from app.contracts.pipeline import Proposal
from app.pipeline import media
from app.providers import retry
from app.providers.errors import TransportError
from app.runs import voice_clips
from app.runs.timeline import plan_render

from .test_anchored_render import _padded_tone
from .test_media import _RUN, _Clips, _engines, _Mem, _two_blocks

_NO_FFMPEG = shutil.which("ffmpeg") is None


def _with_text(proposal: Proposal, block_id: str, text: str) -> Proposal:
    blocks = [
        b.model_copy(update={"text": text}) if b.block_id == block_id else b for b in proposal.script.blocks
    ]
    return proposal.model_copy(update={"script": proposal.script.model_copy(update={"blocks": blocks})})


@pytest.mark.skipif(_NO_FFMPEG, reason="ffmpeg is not on PATH")
async def test_speak_block_and_ensure_clips_store_the_same_trimmed_clip_under_the_same_uri() -> None:
    padded = _padded_tone(0.5, 1.0)
    agent_side, review_side = _Mem(), _Mem()

    measured = media.speak_block(agent_side, _RUN.id, "coral", lambda _text: (padded, 1.5), "alpha")
    speech = _Clips({"alpha": (padded, 1.5), "beta": (padded, 1.5)})
    await _engines(review_side, speech).voice(_RUN, _two_blocks(), voice_id="coral")

    uri = voice_clips.clip_uri(agent_side, _RUN.id, "coral", "alpha")
    assert measured == pytest.approx(0.5 + media.TAIL_S, abs=0.05)
    assert agent_side.objects[uri] == review_side.objects[uri]
    assert media.wav_seconds(agent_side.objects[uri]) == pytest.approx(measured)
    side = uri.removesuffix(".wav") + ".json"
    assert (
        json.loads(agent_side.objects[side])
        == json.loads(review_side.objects[side])
        == {"duration_s": measured}
    )


def test_an_old_untrimmed_block_clip_is_never_reused() -> None:
    storage = _Mem()
    folder = storage.mezz_uri(_RUN.id).removesuffix("pre/mezz.mp4")
    old = f"{folder}voice/{hashlib.sha256(b'coral\nalpha').hexdigest()}.wav"
    storage.objects[old] = b"untrimmed"
    storage.objects[old.removesuffix(".wav") + ".json"] = json.dumps({"duration_s": 9.0}).encode()
    calls: list[str] = []

    def speaker(text: str) -> tuple[bytes, float]:
        calls.append(text)
        return b"not-a-wav", 1.25

    assert media.speak_block(storage, _RUN.id, "coral", speaker, "alpha") == 1.25
    assert calls == ["alpha"]
    assert voice_clips.clip_uri(storage, _RUN.id, "coral", "alpha") != old


@pytest.mark.parametrize("text", ["", "   \n"])
def test_speak_block_never_sends_empty_text_to_tts(text: str) -> None:
    storage = _Mem()

    def speaker(_text: str) -> tuple[bytes, float]:
        raise AssertionError("TTS called with empty text")

    assert media.speak_block(storage, _RUN.id, "coral", speaker, text) == 0.0
    assert media.speak_line(storage, _RUN.id, "coral", speaker, text) == 0.0
    assert storage.objects == {}


async def test_an_empty_block_has_no_clip_target_and_plays_silence() -> None:
    proposal = _with_text(_two_blocks(), "b2", "  ")
    storage = _Mem()
    targets = voice_clips.clip_targets(storage, _RUN.id, proposal, "coral")
    assert [t.key for t in targets] == ["b1"]

    speech = _Clips({"alpha": (b"wav-alpha", 0.4)})
    await _engines(storage, speech).voice(_RUN, proposal, voice_id="coral")
    assert speech.texts == ["alpha"]

    units = plan_render(proposal, voice="ai", fps=0, segments=[], clip_seconds={"b1": 0.4})
    assert [(u.block_id, u.audio) for u in units] == [("b1", "clip"), (None, "silence")]


async def test_speak_inside_ensure_clips_returns_silence_for_empty_text() -> None:
    def speaker(_text: str) -> tuple[bytes, float]:
        raise AssertionError("TTS called with empty text")

    wav, seconds = await media._speak(speaker, " ")  # pyright: ignore[reportPrivateUsage]
    assert seconds == 0.0 and media.wav_seconds(wav) == 0.0


def test_speak_block_waits_out_a_transport_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    monkeypatch.setattr(
        retry,
        "DEFAULT",
        retry.Backoff(
            sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0], jitter=lambda: 1.0
        ),
    )
    storage = _Mem()

    def speaker(_text: str) -> tuple[bytes, float]:
        if now[0] < 30.0:
            raise TransportError("provider returned 503")
        return b"wav", 1.0

    assert media.speak_block(storage, _RUN.id, "coral", speaker, "alpha") == 1.0
    assert now[0] >= 30.0
