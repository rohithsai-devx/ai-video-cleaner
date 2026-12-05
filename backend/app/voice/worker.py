"""Synthesize a cache entry and announce its availability after commit."""

import asyncio
import logging
import tempfile
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from psycopg.types.json import Jsonb

from app.providers import Call, ProviderError, Providers, build
from app.providers.recorder import recorder
from app.shared.audio import measure_loudness
from app.shared.config import get_settings
from app.shared.db import worker_tx
from app.shared.events import publish
from app.shared.job_state import JobFailure, update_job
from app.shared.storage import GcsStorage
from app.videos.schemas import AudioReadyData

log = logging.getLogger(__name__)


@lru_cache
def _providers() -> Providers:
    return build(get_settings(), recorder=recorder())


async def process_voice(workspace_id: UUID, video_id: UUID, job_id: UUID, storage: GcsStorage) -> None:
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute(
            "select key, text, voice_id from voice_clips where job_id = %s and status = 'pending'",
            (job_id,),
        )
        clip = await cur.fetchone()
    if clip is None or not await update_job(workspace_id, video_id, job_id, pct=10):
        return
    uri = storage.voice_uri(workspace_id, clip["key"])
    try:
        call = Call(workspace_id=str(workspace_id), video_id=str(video_id), stage="tts")
        async with asyncio.timeout(120):
            spoken = await asyncio.to_thread(_providers().synthesize, call, clip["text"], clip["voice_id"])
        with tempfile.TemporaryDirectory() as tmp:
            audio_path = Path(tmp) / "narration.wav"
            audio_path.write_bytes(spoken.audio)
            loudness_lufs = await measure_loudness(audio_path)
        if not await update_job(workspace_id, video_id, job_id, pct=85, cancellable=False):
            return
        async with asyncio.timeout(120):
            await storage.put(uri, spoken.audio, "audio/wav")
    except ProviderError as exc:
        await _failed(workspace_id, job_id, "The speech provider could not generate this line.")
        raise JobFailure("provider_failed", "The speech provider could not generate this line.") from exc
    except TimeoutError:
        await _failed(workspace_id, job_id, "Narration synthesis timed out.")
        raise
    except Exception:
        await _failed(workspace_id, job_id, "Narration synthesis failed.")
        raise

    filter_doc = Jsonb(
        {"voice": {"mode": "ai", "voice_id": clip["voice_id"]}, "lines": [{"text": clip["text"]}]}
    )
    async with worker_tx(workspace_id) as conn:
        await conn.execute(
            """update voice_clips set status = 'ready', uri = %s, dur = %s, loudness_lufs = %s
               where job_id = %s and status = 'pending'""",
            (uri, spoken.duration_s, loudness_lufs, job_id),
        )
        cur = await conn.execute(
            """select distinct docs.video_id, line->>'id' as line_id
               from (select video_id, doc from edit_drafts where doc @> %s
                     union all select video_id, doc from edit_versions where doc @> %s) docs,
                    lateral jsonb_array_elements(docs.doc->'lines') as line
               where line->>'text' = %s""",
            (filter_doc, filter_doc, clip["text"]),
        )
        listeners = await cur.fetchall()

    if listeners:
        # The draft read signs the same stored object when a client reconnects.
        try:
            [url] = await storage.sign(uri)
        except Exception:
            log.warning("Could not sign narration clip %s for its readiness event", uri, exc_info=True)
            return
        if url:
            for listener in listeners:
                await publish(
                    listener["video_id"],
                    "audio.ready",
                    AudioReadyData(line_id=listener["line_id"], dur=spoken.duration_s, url=url),
                )


async def _failed(workspace_id: UUID, job_id: UUID, message: str) -> None:
    async with worker_tx(workspace_id) as conn:
        await conn.execute(
            "update voice_clips set status = 'failed', error = %s where job_id = %s and status = 'pending'",
            (message, job_id),
        )
