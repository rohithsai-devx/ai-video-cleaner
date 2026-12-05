"""Turn a confirmed upload into source media, a context index and the first draft."""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

from google.api_core.exceptions import NotFound
from psycopg import OperationalError

from app.contracts.editdoc import (
    BackgroundSettings,
    CaptionSettings,
    Clip,
    CursorSettings,
    EditDoc,
    Effects,
    VoiceSettings,
)
from app.contracts.enums import VideoStatus
from app.contracts.pipeline import PreprocessResult, Word
from app.contracts.preferences import Preferences
from app.edits.service import create_initial_draft
from app.pipeline.context import Click, build_context, to_recording_time, to_source_time
from app.pipeline.media import MediaError, RecordingTooLong, preprocess
from app.providers import Call, ProviderError, build
from app.providers.recorder import recorder
from app.shared import events
from app.shared.config import get_settings
from app.shared.db import worker_tx
from app.shared.job_state import JobFailure, update_job
from app.shared.storage import GcsStorage
from app.videos.schemas import DraftChangedData, VideoStatusData

log = logging.getLogger(__name__)


async def _publish_status(video_id: UUID, status: VideoStatus, stage: str | None = None) -> None:
    await events.publish(video_id, "video.status", VideoStatusData(status=status, stage=stage))


async def _prepare(workspace_id: UUID, video_id: UUID) -> dict[str, Any] | None:
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute(
            "update videos set status = 'processing' where id = %s and status = 'uploaded' returning *",
            (video_id,),
        )
        row = await cur.fetchone()
        if row is None:
            cur = await conn.execute("select * from videos where id = %s", (video_id,))
            current = await cur.fetchone()
            if current is not None and current["status"] == "failed":
                raise JobFailure("internal", current["error"] or "The upload could not be prepared.")
            return (
                current if current is not None and current["status"] in ("processing", "drafting") else None
            )
    await _publish_status(video_id, "processing", "Preparing media")
    return row


async def _read_clicks(workspace_id: UUID, video_id: UUID, media: PreprocessResult) -> list[Click]:
    async with worker_tx(workspace_id) as conn:
        result = await conn.execute(
            "select t, x, y, kind, source, confidence from input_events"
            " where video_id = %s and kind = 'click' and source <> 'vision' order by t, id",
            (video_id,),
        )
        rows = await result.fetchall()
    clicks: list[Click] = []
    for row in rows:
        t = to_source_time(row["t"], media.removed_spans)
        if t is not None and 0 <= t < media.duration:
            clicks.append(Click.model_validate({**row, "t": t}))
    return clicks


async def _finish_draft(
    workspace_id: UUID,
    video_id: UUID,
    media: PreprocessResult,
    storage: GcsStorage,
    doc: EditDoc,
    vision: list[Click],
) -> None:
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute("select status from videos where id = %s for update", (video_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "drafting":
            return
        if vision:
            async with conn.cursor() as cur:
                await cur.executemany(
                    "insert into input_events (workspace_id, video_id, t, kind, x, y, source, confidence)"
                    " values (%s, %s, %s, 'click', %s, %s, 'vision', %s)",
                    [
                        (
                            workspace_id,
                            video_id,
                            to_recording_time(c.t, media.removed_spans),
                            c.x,
                            c.y,
                            c.confidence,
                        )
                        for c in vision
                    ],
                )
        await create_initial_draft(conn, workspace_id, video_id, doc)
        await conn.execute(
            "update videos set status = 'ready', duration_s = %s, fps = %s, width = %s, height = %s,"
            " mezz_uri = %s, audio_uri = %s, peaks_uri = %s, poster_uri = %s, context_uri = %s,"
            " loudness_lufs = %s, error = null where id = %s",
            (
                media.duration,
                media.fps,
                media.width,
                media.height,
                media.mezz_uri,
                media.audio_uri,
                media.peaks_uri,
                storage.poster_uri(video_id),
                storage.context_uri(video_id),
                media.loudness_lufs,
                video_id,
            ),
        )
    await events.publish(video_id, "draft.changed", DraftChangedData(rev=1, by="agent"))
    await _publish_status(video_id, "ready")


async def _run(workspace_id: UUID, video_id: UUID, job_id: UUID, storage: GcsStorage) -> None:
    row = await _prepare(workspace_id, video_id)
    if row is None:
        return
    settings = get_settings()
    bundle = build(settings, frame_reader=storage.download_bytes, recorder=recorder())
    transcribe_call = Call(workspace_id=str(workspace_id), video_id=str(video_id), stage="transcribe")

    def transcribe(path: Path) -> list[Word]:
        key = (
            settings.openai_api_key
            if settings.transcribe_provider == "openai"
            else settings.elevenlabs_api_key
        )
        if not key.get_secret_value().strip():
            raise ProviderError("transcription provider is not configured", retryable=False)
        return bundle.transcribe(transcribe_call, str(path))

    if not await update_job(workspace_id, video_id, job_id, pct=10):
        return
    media = await preprocess(
        storage, video_id, row["raw_uri"], transcribe=transcribe, self_spans=row["self_spans"]
    )
    if not await update_job(workspace_id, video_id, job_id, pct=65):
        return
    context, active_segments, vision = await build_context(
        media,
        surface=row["capture_surface"],
        captured=await _read_clicks(workspace_id, video_id, media),
        bundle=bundle if settings.gemma_base_url.strip() else None,
        call=transcribe_call.model_copy(update={"stage": "vlm_context"}),
    )
    await storage.put(storage.context_uri(video_id), json.dumps(context).encode(), "application/json")
    async with worker_tx(workspace_id) as conn:
        changed = await conn.execute(
            "update videos set status = 'drafting' where id = %s and status = 'processing'",
            (video_id,),
        )
    if changed.rowcount:
        await _publish_status(video_id, "drafting", "Creating initial draft")
    if not await update_job(workspace_id, video_id, job_id, pct=90):
        return
    prefs = Preferences.model_validate(row["settings"])
    doc = EditDoc(
        clips=[Clip(id=seg.seg_id, src=(seg.start, seg.end)) for seg in active_segments],
        voice=VoiceSettings(mode="original"),
        captions=CaptionSettings(enabled=prefs.captions.enabled, style=prefs.captions.style),
        effects=Effects(
            cursor=CursorSettings(highlight=prefs.style.cursor_highlight),
            background=BackgroundSettings(enabled=prefs.style.background),
        ),
    )
    await _finish_draft(workspace_id, video_id, media, storage, doc, vision)


async def process_upload(workspace_id: UUID, video_id: UUID, job_id: UUID, storage: GcsStorage) -> None:
    try:
        async with asyncio.timeout(1500):
            await _run(workspace_id, video_id, job_id, storage)
        return
    except OperationalError:
        raise  # the dispatcher will redeliver after the database reconnects
    except JobFailure:
        raise
    except Exception as exc:
        match exc:
            case RecordingTooLong():
                error = JobFailure("encoder_failed", str(exc).capitalize() + ".")
            case NotFound():
                error = JobFailure("source_missing", "The uploaded recording is missing.")
            case ProviderError():
                error = JobFailure("provider_failed", "The recording could not be transcribed.")
            case TimeoutError():
                error = JobFailure("timed_out", "Preparing the recording exceeded its time limit.")
            case MediaError() | OSError():
                error = JobFailure(
                    "encoder_failed", "The uploaded recording could not be decoded or encoded."
                )
            case _:
                error = JobFailure("internal", "The uploaded recording could not be prepared.")
        log.warning("Preprocessing video %s failed with %s", video_id, error.error.code, exc_info=True)
        async with worker_tx(workspace_id) as conn:
            cur = await conn.execute(
                "update videos set status = 'failed', error = %s where id = %s"
                " and status in ('uploaded', 'processing', 'drafting')",
                (error.error.message, video_id),
            )
        if cur.rowcount:
            await _publish_status(video_id, "failed")
        raise error from exc
