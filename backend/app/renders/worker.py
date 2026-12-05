"""Build an immutable version's playback plan and store the encoded result."""

import asyncio
import logging
from collections.abc import Coroutine
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from google.api_core.exceptions import NotFound
from pydantic import TypeAdapter

from app.contracts.editdoc import EditDoc, EditDocView, PlaybackPlan
from app.edits.media import read_playback
from app.renders.encode import encode_video
from app.renders.schemas import RenderPreset
from app.renders.service import FORMATS
from app.renders.subtitles import write_srt
from app.shared.db import worker_tx
from app.shared.errors import ApiProblem
from app.shared.ffmpeg import MediaError
from app.shared.job_state import JobFailure, job_active, update_job
from app.shared.storage import GcsStorage

log = logging.getLogger(__name__)
_PRESET = TypeAdapter(RenderPreset)


async def process_render(workspace_id: UUID, video_id: UUID, job_id: UUID, storage: GcsStorage) -> None:
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute(
            """select r.uri, r.preset, v.doc from renders r join edit_versions v on v.id = r.version_id
               where r.job_id = %s and r.video_id = %s""",
            (job_id, video_id),
        )
        render = await cur.fetchone()
    if render is None or render["uri"] is not None:
        return
    if not await update_job(workspace_id, video_id, job_id, pct=5):
        return
    doc = EditDoc.model_validate(render["doc"])
    preset = _PRESET.validate_python(render["preset"])
    ext, mime = FORMATS[preset]
    uri = storage.render_uri(video_id, job_id, ext)

    try:
        ready = await _await_plan(workspace_id, video_id, job_id, doc, storage)
        if ready is None:
            return
        doc_view, plan = ready
        with TemporaryDirectory(prefix="avc-render-") as tmp:
            work = Path(tmp)
            output = work / f"export.{ext}"
            if preset == "srt":
                write_srt(output, plan.captions)
            else:
                mezz = work / "mezz.mp4"
                await storage.download_to(plan.mezz_url, mezz)
                audio_paths = {}
                for line in plan.lines:
                    if line.audio_url and line.audio_url not in audio_paths:
                        if not await job_active(workspace_id, job_id):
                            return
                        path = work / f"narration-{len(audio_paths)}.wav"
                        await storage.download_to(line.audio_url, path)
                        audio_paths[line.audio_url] = path

                async def progress(pct: int) -> bool:
                    return await update_job(workspace_id, video_id, job_id, pct=pct)

                if not await progress(20) or not await _encode_until_cancelled(
                    workspace_id,
                    job_id,
                    encode_video(mezz, audio_paths, doc_view, plan, preset, output, progress),
                ):
                    return

            if not await update_job(workspace_id, video_id, job_id, pct=95, cancellable=False):
                return
            await storage.upload_file(uri, output, mime)
    except (NotFound, ApiProblem) as exc:
        raise JobFailure("source_missing", "The processed recording or narration is unavailable.") from exc
    except MediaError as exc:
        log.warning("FFmpeg failed for render job %s: %s", job_id, exc)
        raise JobFailure("encoder_failed", "The encoder could not export this version.") from exc

    async with worker_tx(workspace_id) as conn:
        await conn.execute("update renders set uri = %s where job_id = %s", (uri, job_id))


async def _await_plan(
    workspace_id: UUID, video_id: UUID, job_id: UUID, doc: EditDoc, storage: GcsStorage
) -> tuple[EditDocView, PlaybackPlan] | None:
    try:
        async with asyncio.timeout(300):
            while await job_active(workspace_id, job_id):
                async with worker_tx(workspace_id) as conn:
                    inputs = await read_playback(conn, video_id, [doc])
                audio = [line.audio for line in inputs.docs[0].lines if line.audio is not None]
                if any(clip.status == "failed" for clip in audio):
                    raise JobFailure("provider_failed", "Narration failed for one or more lines.")
                if all(clip.status == "ready" for clip in audio):
                    [(doc_view, plan, _)] = await inputs.build(storage, signed=False)
                    return doc_view, plan
                await asyncio.sleep(0.5)
    except TimeoutError as exc:
        raise JobFailure("timed_out", "Narration was still preparing when the export timed out.") from exc
    return None


async def _encode_until_cancelled(
    workspace_id: UUID, job_id: UUID, encode: Coroutine[Any, Any, bool]
) -> bool:
    task = asyncio.create_task(encode)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=0.5)
            if done:
                return task.result()
            if not await job_active(workspace_id, job_id):
                return False
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
