"""Content-addressed AI voice clips: the key, and whether a block's clip exists yet.

Shared by the voice task and render (app.pipeline.media) and the review API's preview. A clip is
keyed by the resolved provider voice and the line, so a block whose text did not change reuses it.
The wav is written first and a JSON sidecar with the measured duration last; the sidecar marks it done.
"""

import asyncio
import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from app.contracts.pipeline import Proposal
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


def clip_uri(storage: GcsStorage, run_id: UUID, voice_id: str, text: str) -> str:
    """Content-addressed clip key: the resolved provider voice and the line, so equal lines share a clip."""
    digest = hashlib.sha256(f"{voice_id}\n{text}".encode()).hexdigest()
    folder = storage.mezz_uri(run_id).removesuffix("pre/mezz.mp4")
    return f"{folder}voice/{digest}.wav"


def sidecar(wav_uri: str) -> str:
    return wav_uri.removesuffix(".wav") + ".json"


def failure_marker(wav_uri: str) -> str:
    """Written by the voice task when a block's speech failed after its retries."""
    return wav_uri.removesuffix(".wav") + ".failed.json"


async def failed_blocks(
    storage: GcsStorage, run_id: UUID, proposal: Proposal, voice_id: str, clips: dict[str, ClipRef | None]
) -> dict[str, int]:
    """Blocks with no clip whose voice task gave up, with how many times it failed."""
    out: dict[str, int] = {}
    for block in proposal.script.blocks:
        if clips.get(block.block_id) is not None:
            continue
        marker = failure_marker(clip_uri(storage, run_id, voice_id, block.text))
        if await storage.exists(marker):
            raw = await asyncio.to_thread(storage.download_bytes, marker)
            out[block.block_id] = int(json.loads(raw).get("failures", 1))
    return out


async def existing_clips(
    storage: GcsStorage, run_id: UUID, proposal: Proposal, voice_id: str
) -> dict[str, ClipRef | None]:
    """Each block's clip when its sidecar exists (written after the wav), else None."""
    found: dict[str, ClipRef | None] = {}
    for block in proposal.script.blocks:
        uri = clip_uri(storage, run_id, voice_id, block.text)
        found[block.block_id] = await read_clip(storage, uri)
    return found


async def read_clip(storage: GcsStorage, uri: str) -> ClipRef | None:
    side = sidecar(uri)
    if not await storage.exists(side):
        return None
    raw = await asyncio.to_thread(storage.download_bytes, side)
    return ClipRef(uri=uri, duration_s=float(json.loads(raw)["duration_s"]))
