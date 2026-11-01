"""Tests-only API entrypoint: the app with the fixture engines and the in-process worker.

``app.main`` has one mode, real providers. UI-only demos and the frontend Playwright suite start
this ASGI app instead, from ``backend/``:

    uv run uvicorn tests.e2e.app:app --port 8000

It needs the compose services (Postgres, Redis, fake GCS) and ``DATABASE_URL_WORKER``. Never run
it next to ``pytest`` on the same database.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.main import create_app
from app.pipeline.relay import run_in_process
from app.shared import db
from app.shared.config import get_settings
from app.shared.storage import get_storage
from tests.fixtures.engines import FixtureEngines


@asynccontextmanager
async def _in_process_worker() -> AsyncIterator[None]:
    s = get_settings()
    if not s.database_url_worker:
        raise RuntimeError("the tests-only API needs DATABASE_URL_WORKER")
    storage = get_storage()
    await db.open_worker_pool(s.database_url_worker)
    stop = asyncio.Event()
    task = asyncio.create_task(run_in_process(stop, FixtureEngines(storage), storage))
    try:
        yield
    finally:
        stop.set()
        try:
            await asyncio.wait_for(task, timeout=10)
        except TimeoutError:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await db.close_worker_pool()


def _with_in_process_worker(app: FastAPI) -> FastAPI:
    base = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(instance: FastAPI) -> AsyncIterator[None]:
        async with base(instance):
            async with _in_process_worker():
                yield

    app.router.lifespan_context = lifespan
    return app


app = _with_in_process_worker(create_app())
