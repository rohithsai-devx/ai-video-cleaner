"""Best-effort provider-call traces, independent of the pipeline stage transaction."""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

from app.providers.bundle import CallLog, Recorder
from app.shared import db
from app.shared.config import get_settings

log = logging.getLogger(__name__)


async def _insert(url: str, row: CallLog) -> None:
    # connect_as checks that this connection is app_worker and cannot bypass RLS.
    async with await db.connect_as(url, db.WORKER_ROLE) as conn, conn.transaction():
        await conn.execute("select set_config('app.workspace_id', %s, true)", (row.workspace_id,))
        await conn.execute(
            "insert into provider_calls"
            " (workspace_id, video_id, stage, provider, model, ok, latency_ms, error)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                row.workspace_id,
                row.video_id,
                row.stage,
                row.provider,
                row.model,
                row.ok,
                row.latency_ms,
                row.error,
            ),
        )


def recorder() -> Recorder:
    """Return a synchronous recorder safe to call from either a worker thread or an event loop."""
    url = get_settings().database_url_worker

    def record(row: CallLog) -> None:
        try:
            if not url:
                raise RuntimeError("DATABASE_URL_WORKER is required for provider call traces")
            # Providers are synchronous; a dedicated thread lets us wait for the insert even
            # when a caller invokes a provider directly from an asyncio event loop.
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(asyncio.run, _insert(url, row)).result()
        except Exception:
            log.warning("could not record provider call for video %s", row.video_id, exc_info=True)

    return record
