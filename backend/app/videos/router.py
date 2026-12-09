"""Videos: create + upload session, confirm upload, library list, detail."""

import base64
import binascii
import json
import logging
import re
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Query, status
from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter
from sse_starlette.event import ServerSentEvent
from sse_starlette.sse import EventSourceResponse

from app.auth import CurrentUser
from app.contracts.preferences import Preferences
from app.shared import events
from app.shared.config import MAX_RECORDING_SECONDS
from app.shared.db import Conn, tenant_tx
from app.shared.db.outbox import enqueue_job
from app.shared.errors import not_found, problem
from app.shared.storage import GcsStorage, StorageDep
from app.videos.retry import FAILED_RUNS_SQL, retry_failed
from app.videos.schemas import (
    InputEventsCreate,
    Page,
    Video,
    VideoCreate,
    VideoCreated,
    VideoEvent,
    VideoStatusData,
    VideoStatusEvent,
    VideoUpdate,
    VideoUploaded,
)

router = APIRouter(tags=["videos"])
log = logging.getLogger(__name__)

_VIDEO_SELECT = (
    "select v.*, (select max(n) from edit_versions where video_id = v.id) as head_version_n,"
    f" {FAILED_RUNS_SQL} as failed_runs from videos v"
)
_VIDEO_EVENT = TypeAdapter(VideoEvent)


async def fetch_video(conn: Conn, video_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(_VIDEO_SELECT + " where v.id = %s", (video_id,))
    return await cur.fetchone()


def to_video(row: dict[str, Any], playback_url: str | None = None, poster_url: str | None = None) -> Video:
    return Video(
        id=str(row["id"]),
        workspace_id=str(row["workspace_id"]),
        title=row["title"],
        status=row["status"],
        duration_s=float(row["duration_s"]) if row["duration_s"] is not None else None,
        width=row["width"],
        height=row["height"],
        fps=float(row["fps"]) if row["fps"] is not None else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        playback_url=playback_url,
        poster_url=poster_url,
        intent=row.get("intent"),
        settings=Preferences.model_validate(row["settings"]) if row.get("settings") else None,
        capture_surface=row.get("capture_surface"),
        error=row.get("error"),
        head_version_n=row.get("head_version_n"),
        failed_runs=row.get("failed_runs") or [],
    )


async def video_with_playback(storage: GcsStorage, row: dict[str, Any]) -> Video:
    """Until renders exist (docs/design/stepwise-editor.md §10), playback is the recording itself."""
    raw_uri = row.get("raw_uri")
    slug = _filename_slug(row["title"])
    extension = PurePosixPath(raw_uri).suffix.lstrip(".") if raw_uri else ""
    original_download_name = f"{slug}-original.{extension}" if raw_uri and extension else None
    playback_url, poster_url, original_download_url = await storage.sign(
        raw_uri,
        row.get("poster_uri"),
        raw_uri,
        download_names=[None, None, original_download_name],
    )
    return to_video(row, playback_url, poster_url).model_copy(
        update={"original_download_url": original_download_url}
    )


def _filename_slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "video"


@router.post("/videos", status_code=status.HTTP_201_CREATED)
async def create_video(body: VideoCreate, user_id: CurrentUser, storage: StorageDep) -> VideoCreated:
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute(
            "select w.id from workspaces w join workspace_members m on m.workspace_id = w.id"
            " where m.user_id = app.uid() order by w.created_at, w.id limit 1"
        )
        ws = await cur.fetchone()
        if ws is None:
            raise problem(status.HTTP_409_CONFLICT, "no_workspace", "user has no workspace")
        cur = await conn.execute(
            "insert into videos (workspace_id, owner_id, title, intent, settings, capture_surface)"
            " values (%s, app.uid(), %s, %s, %s, %s) returning id",
            (ws["id"], body.title, body.intent, Jsonb(body.settings.model_dump()), body.capture_surface),
        )
        row = await cur.fetchone()
        assert row is not None
    video_id: UUID = row["id"]
    # after commit: the session URL is only useful once the row exists
    url = await storage.upload_session(storage.raw_uri(video_id), "video/webm")
    try:
        poster_url: str | None = await storage.upload_session(storage.poster_uri(video_id), "image/jpeg")
    except Exception:  # the poster is optional: never fail the recording over it
        log.warning("poster upload session failed for video %s", video_id, exc_info=True)
        poster_url = None
    return VideoCreated(video_id=str(video_id), upload_url=url, poster_upload_url=poster_url)


@router.post("/videos/{video_id}/uploaded", status_code=status.HTTP_202_ACCEPTED)
async def confirm_upload(
    video_id: UUID,
    user_id: CurrentUser,
    storage: StorageDep,
    body: Annotated[VideoUploaded | None, Body()] = None,
) -> Video:
    async with tenant_tx(user_id) as conn:
        row = await fetch_video(conn, video_id)
    if row is None:
        raise not_found()
    if row["raw_uri"] is not None:
        return await video_with_playback(storage, row)
    meta = body or VideoUploaded()
    if meta.duration_s is not None and meta.duration_s > MAX_RECORDING_SECONDS:
        raise problem(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "too_long",
            f"recording is longer than {MAX_RECORDING_SECONDS} seconds",
        )
    uri = storage.raw_uri(video_id)
    present = await storage.exists(uri)
    poster = storage.poster_uri(video_id)
    try:
        has_poster = await storage.exists(poster)
    except Exception:  # optional, like at create
        log.warning("poster lookup failed for video %s", video_id, exc_info=True)
        has_poster = False
    updated = None
    async with tenant_tx(user_id) as conn:
        if present:
            cur = await conn.execute(
                "update videos set status = 'uploaded', raw_uri = %s,"
                " duration_s = coalesce(%s, duration_s), width = coalesce(%s, width),"
                " height = coalesce(%s, height), fps = coalesce(%s, fps),"
                " poster_uri = coalesce(%s, poster_uri),"
                " self_spans = coalesce(%s, self_spans)"
                " where id = %s and status = 'uploading' returning workspace_id",
                (
                    uri,
                    meta.duration_s,
                    meta.width,
                    meta.height,
                    meta.fps,
                    poster if has_poster else None,
                    Jsonb(meta.self_spans) if meta.self_spans is not None else None,
                    video_id,
                ),
            )
            updated = await cur.fetchone()
            if updated is not None:
                await enqueue_job(
                    conn,
                    workspace_id=updated["workspace_id"],
                    video_id=video_id,
                    kind="preprocess",
                    subject_id=video_id,
                    cancellable=False,
                )
        row = await fetch_video(conn, video_id)
    if row is None:
        raise not_found()
    if row["raw_uri"] is None and not present:
        raise problem(status.HTTP_409_CONFLICT, "upload_missing", "upload not found in storage")
    if row["raw_uri"] is None:
        raise problem(status.HTTP_409_CONFLICT, "wrong_status", f"video is {row['status']}, not uploading")
    if updated is not None:
        await events.publish(video_id, "video.status", VideoStatusData(status="uploaded"))
    return await video_with_playback(storage, row)


def _encode_cursor(created_at: datetime, video_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{video_id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        ts, _, vid = base64.urlsafe_b64decode(cursor.encode()).decode().partition("|")
        return datetime.fromisoformat(ts), UUID(vid)
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_cursor", "invalid cursor") from None


@router.get("/videos")
async def list_videos(
    user_id: CurrentUser,
    storage: StorageDep,
    workspace_id: UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[Video]:
    after = _decode_cursor(cursor) if cursor else None
    where: list[sql.Composable] = [sql.SQL("true")]
    params: list[Any] = []
    if workspace_id is not None:
        where.append(sql.SQL("v.workspace_id = %s"))
        params.append(workspace_id)
    if after is not None:
        where.append(sql.SQL("(v.created_at, v.id) < (%s, %s)"))
        params.extend(after)
    query = sql.SQL("{} where {} order by v.created_at desc, v.id desc limit %s").format(
        sql.SQL(_VIDEO_SELECT), sql.SQL(" and ").join(where)
    )
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute(query, (*params, limit + 1))
        rows = await cur.fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    items = [await video_with_playback(storage, r) for r in rows]
    nxt = _encode_cursor(rows[-1]["created_at"], rows[-1]["id"]) if more else None
    return Page[Video](items=items, next_cursor=nxt)


@router.get("/videos/{video_id}")
async def get_video(video_id: UUID, user_id: CurrentUser, storage: StorageDep) -> Video:
    async with tenant_tx(user_id) as conn:
        row = await fetch_video(conn, video_id)
    if row is None:
        raise not_found()
    return await video_with_playback(storage, row)


@router.patch("/videos/{video_id}")
async def update_video(video_id: UUID, body: VideoUpdate, user_id: CurrentUser, storage: StorageDep) -> Video:
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute("update videos set title = %s where id = %s", (body.title, video_id))
        row = await fetch_video(conn, video_id) if cur.rowcount else None
    if row is None:
        raise not_found()
    return await video_with_playback(storage, row)


@router.post("/videos/{video_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_video(video_id: UUID, user_id: CurrentUser, storage: StorageDep) -> Video:
    """Re-queue every run on this video whose latest attempt failed. 409 when nothing failed."""
    async with tenant_tx(user_id) as conn:
        row = await fetch_video(conn, video_id)
        if row is None:
            raise not_found()
        queued = await retry_failed(conn, row, row["failed_runs"] or [])
        if not queued:
            raise problem(status.HTTP_409_CONFLICT, "wrong_status", "no failed run on this video")
        row = await fetch_video(conn, video_id)
        assert row is not None
    if "preprocess" in queued or "draft" in queued:
        await events.publish(video_id, "video.status", VideoStatusData(status=row["status"]))
    return await video_with_playback(storage, row)


@router.delete("/videos/{video_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_video(video_id: UUID, user_id: CurrentUser) -> None:
    async with tenant_tx(user_id) as conn:
        result = await conn.execute("delete from videos where id = %s", (video_id,))
        if not result.rowcount:
            raise not_found()


@router.get("/videos/{video_id}/events", response_model=VideoEvent)
async def video_events(video_id: UUID, user_id: CurrentUser) -> EventSourceResponse:
    """Send current video status on connect and forward committed video updates."""
    async with tenant_tx(user_id) as conn:
        if await fetch_video(conn, video_id) is None:
            raise not_found()

    async def stream() -> AsyncIterator[ServerSentEvent]:
        async with events.get_redis().pubsub() as subscriber:
            await subscriber.subscribe(events.channel(video_id))
            # Wait for Subscribe's acknowledgement before reading the snapshot.
            if await subscriber.get_message(timeout=5) is None:
                return
            async with tenant_tx(user_id) as conn:
                row = await fetch_video(conn, video_id)
            if row is None:
                return
            current = VideoStatusEvent(type="video.status", data=VideoStatusData(status=row["status"]))
            yield ServerSentEvent(event=current.type, data=current.model_dump_json())
            async for message in subscriber.listen():
                if message["type"] != "message":
                    continue
                try:
                    payload = json.loads(message["data"])
                    event = _VIDEO_EVENT.validate_python({"type": payload["event"], "data": payload["data"]})
                except (KeyError, TypeError, ValueError):
                    continue
                yield ServerSentEvent(event=event.type, data=event.model_dump_json())

    return EventSourceResponse(stream(), send_timeout=30)


@router.post("/videos/{video_id}/input-events", status_code=status.HTTP_204_NO_CONTENT)
async def add_input_events(video_id: UUID, body: InputEventsCreate, user_id: CurrentUser) -> None:
    async with tenant_tx(user_id) as conn:
        row = await fetch_video(conn, video_id)
        if row is None:
            raise not_found()
        async with conn.cursor() as cur:
            await cur.executemany(
                "insert into input_events (workspace_id, video_id, t, kind, x, y, button, source, confidence)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, 1)",
                [
                    (row["workspace_id"], video_id, e.t, e.kind, e.x, e.y, e.button, body.source)
                    for e in body.events
                ],
            )
