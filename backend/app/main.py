"""FastAPI application."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.auth.router import router as auth_router
from app.runs.router import router as runs_router
from app.shared import db, events
from app.shared.config import get_settings
from app.shares.router import router as shares_router
from app.videos.router import router as videos_router


def create_app(*, manage_pool: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if not manage_pool:
            yield
            return
        s = get_settings()
        await db.open_pool(s.database_url_api, min_size=s.db_pool_min_size, max_size=s.db_pool_max_size)
        try:
            yield
        finally:
            await events.close_redis()
            await db.close_pool()

    app = FastAPI(title="AI Video Cleaner API", version="0.1.0", lifespan=lifespan)
    for r in (auth_router, videos_router, runs_router, shares_router):
        app.include_router(r)
    _sse_only_openapi(app)
    return app


def _sse_only_openapi(app: FastAPI) -> None:
    """FastAPI documents a response model as application/json; the events route is text/event-stream only."""
    base = app.openapi

    def openapi() -> dict[str, object]:
        if app.openapi_schema is None:
            spec = base()
            for path, item in spec.get("paths", {}).items():
                if path.endswith("/events"):
                    item["get"]["responses"]["200"]["content"].pop("application/json", None)
        return app.openapi_schema  # type: ignore[return-value]

    app.openapi = openapi  # type: ignore[method-assign]


app = create_app()
