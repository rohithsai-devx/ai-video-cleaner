"""FastAPI application."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth.router import router as auth_router
from app.chats.router import router as chats_router
from app.contracts.errors import ApiError, InvalidRequest
from app.edits.router import router as edits_router
from app.jobs.router import router as jobs_router
from app.preferences.router import router as preferences_router
from app.renders.router import router as renders_router
from app.shared import db, events
from app.shared.config import get_settings
from app.shared.errors import ApiProblem, api_problem_handler, http_exception_handler, validation_handler
from app.shares.router import router as shares_router
from app.videos.router import router as videos_router
from app.voice.router import router as voice_router

# Server-sent event routes: documented with their event model, served as text/event-stream only.
SSE_PATHS = ("/videos/{video_id}/events", "/chats/{chat_id}/stream")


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
    for r in (
        auth_router,
        videos_router,
        shares_router,
        preferences_router,
        voice_router,
        edits_router,
        chats_router,
        renders_router,
        jobs_router,
    ):
        app.include_router(r)
    app.add_exception_handler(ApiProblem, api_problem_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_handler)
    _shape_openapi(app)
    return app


def _shape_openapi(app: FastAPI) -> None:
    """Make the spec say what the app answers:
    - SSE routes are text/event-stream only (the event model stays as the stream's schema, so the generated
      client types each frame);
    - FastAPI's own 422 `HTTPValidationError` becomes `InvalidRequest` (validation_handler answers it);
    - every operation gets a `default` error of `ApiError`, so clients type all failures as `{code, message}`.
    """
    base = app.openapi
    error_ref = {"$ref": "#/components/schemas/ApiError"}
    invalid_ref = "#/components/schemas/InvalidRequest"

    def openapi() -> dict[str, object]:
        if app.openapi_schema is None:
            spec = base()
            schemas = spec.setdefault("components", {}).setdefault("schemas", {})
            for model in (ApiError, InvalidRequest):
                defs = model.model_json_schema(
                    mode="serialization", ref_template="#/components/schemas/{model}"
                )
                for name, sub in defs.pop("$defs", {}).items():
                    schemas.setdefault(name, sub)
                schemas[model.__name__] = defs
            schemas.pop("HTTPValidationError", None)
            schemas.pop("ValidationError", None)
            for path, item in spec.get("paths", {}).items():
                for op in item.values():
                    responses = op.setdefault("responses", {})
                    for resp in responses.values():
                        media = resp.get("content", {}).get("application/json", {})
                        if media.get("schema", {}).get("$ref", "").endswith("/HTTPValidationError"):
                            media["schema"] = {"$ref": invalid_ref}
                    responses.setdefault(
                        "default",
                        {"description": "Error", "content": {"application/json": {"schema": error_ref}}},
                    )
                if path in SSE_PATHS:
                    content = item["get"]["responses"]["200"]["content"]
                    content["text/event-stream"] = content.pop("application/json")
        return app.openapi_schema  # type: ignore[return-value]

    app.openapi = openapi  # type: ignore[method-assign]


app = create_app()
