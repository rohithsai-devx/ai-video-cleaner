"""Content-addressed AI voice clips: the key, and whether a block's clip exists yet.

Shared by the voice task and render (app.pipeline.media) and the review API's preview. A clip is
keyed by the resolved provider voice and the line, so a block whose text did not change reuses it.
The wav is written first and a JSON sidecar with the measured duration last; the sidecar marks it done.

Anchored narration (``timeline.voiced_lines``) speaks one clip per line instead of one per block. A
line clip has its own key space (apart from the block's clip even when the texts match; both are
stored with their trailing pause trimmed) and is found under the clip key ``block_id#k``.
"""

import asyncio
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from app.contracts.pipeline import Proposal
from app.runs.timeline import voiced_lines
from app.shared.config import get_settings
from app.shared.storage import GcsStorage


@dataclass(frozen=True)
class ClipRef:
    """One block's AI voice clip: the wav object and its measured length."""

    uri: str
    duration_s: float


def resolve_voice(voice_id: str | None) -> str:
    """The provider voice a clip is spoken in; part of the clip key (same fallback as the bundle)."""
    return voice_id or get_settings().openai_speech_voice


def speakable(text: str) -> bool:
    """Whether a text has anything to voice. Empty or blank text is never sent to TTS."""
    return bool(text.strip())


def clip_uri(storage: GcsStorage, run_id: UUID, voice_id: str, text: str) -> str:
    """Content-addressed key of a block's clip (tail-trimmed): the resolved provider voice and the text.

    Block clips are trimmed since 2026-11; untrimmed ones (``voice/<sha of voice, text>.wav``) live
    under the old key and are never reused, so an older run's preview speaks each block once more.
    """
    digest = hashlib.sha256(f"{voice_id}\nblock\n{text}".encode()).hexdigest()
    folder = storage.mezz_uri(run_id).removesuffix("pre/mezz.mp4")
    return f"{folder}voice/block-{digest}.wav"


def line_clip_uri(storage: GcsStorage, run_id: UUID, voice_id: str, text: str) -> str:
    """Content-addressed key of one anchored line's clip (tail-trimmed), apart from block clips."""
    digest = hashlib.sha256(f"{voice_id}\nline\n{text}".encode()).hexdigest()
    folder = storage.mezz_uri(run_id).removesuffix("pre/mezz.mp4")
    return f"{folder}voice/line-{digest}.wav"


@dataclass(frozen=True)
class ClipTarget:
    """One clip a version needs: its clip key, its block, the text spoken, and where it is stored."""

    key: str  # block_id, or block_id#k for a line
    block_id: str
    text: str
    uri: str
    line: bool


def clip_targets(
    storage: GcsStorage, run_id: UUID, proposal: Proposal, voice_id: str, *, blocks: Iterable[str] = ()
) -> list[ClipTarget]:
    """Every clip this version plays: each voiced block's lines, every other block's own clip.

    A block with empty text has no clip: the timeline plays its picture under silence.

    ``blocks`` also asks for these blocks' own clips (render's fallback for lines it could not place).
    """
    voiced = voiced_lines(proposal.script, proposal.edit_plan.entries)
    extra = set(blocks)
    out: list[ClipTarget] = []
    for block in proposal.script.blocks:
        lines = voiced.get(block.block_id)
        if lines:
            for k, line in enumerate(lines):
                uri = line_clip_uri(storage, run_id, voice_id, line.text)
                out.append(ClipTarget(f"{block.block_id}#{k}", block.block_id, line.text, uri, True))
        if (not lines or block.block_id in extra) and speakable(block.text):
            uri = clip_uri(storage, run_id, voice_id, block.text)
            out.append(ClipTarget(block.block_id, block.block_id, block.text, uri, False))
    return out


def sidecar(wav_uri: str) -> str:
    return wav_uri.removesuffix(".wav") + ".json"


def failure_marker(wav_uri: str) -> str:
    """Written by the voice task when a block's speech failed after its retries."""
    return wav_uri.removesuffix(".wav") + ".failed.json"


async def failed_blocks(
    storage: GcsStorage, run_id: UUID, proposal: Proposal, voice_id: str, clips: dict[str, ClipRef | None]
) -> dict[str, int]:
    """Blocks with a clip missing whose voice task gave up, with how many times it failed (the most
    of any of its line clips)."""
    out: dict[str, int] = {}
    for target in clip_targets(storage, run_id, proposal, voice_id):
        if clips.get(target.key) is not None:
            continue
        marker = failure_marker(target.uri)
        if await storage.exists(marker):
            raw = await asyncio.to_thread(storage.download_bytes, marker)
            count = int(json.loads(raw).get("failures", 1))
            out[target.block_id] = max(out.get(target.block_id, 0), count)
    return out


async def existing_clips(
    storage: GcsStorage, run_id: UUID, proposal: Proposal, voice_id: str
) -> dict[str, ClipRef | None]:
    """Each clip by clip key (``clip_targets``) when its sidecar exists (written after the wav), else None."""
    found: dict[str, ClipRef | None] = {}
    for target in clip_targets(storage, run_id, proposal, voice_id):
        found[target.key] = await read_clip(storage, target.uri)
    return found


async def read_clip(storage: GcsStorage, uri: str) -> ClipRef | None:
    side = sidecar(uri)
    if not await storage.exists(side):
        return None
    raw = await asyncio.to_thread(storage.download_bytes, side)
    return ClipRef(uri=uri, duration_s=float(json.loads(raw)["duration_s"]))
