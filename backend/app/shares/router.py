"""Share links: create one for a video, and the public share page data."""

import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response, status

from app.auth import CurrentUser
from app.contracts.enums import ShareKind
from app.renders.service import queue_render
from app.shared.config import get_settings
from app.shared.db import anon_tx, tenant_tx
from app.shared.errors import ApiProblem, not_found, problem
from app.shared.storage import StorageDep
from app.shares.schemas import (
    CleanedShareUnavailable,
    ShareCreate,
    ShareCreated,
    ShareLink,
    SharePublic,
)

router = APIRouter(tags=["shares"])


@router.post(
    "/videos/{video_id}/shares",
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_200_OK: {"model": ShareCreated}},
)
async def create_share(
    video_id: UUID, body: ShareCreate, user_id: CurrentUser, response: Response
) -> ShareCreated:
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute(
            "select workspace_id, raw_uri from videos where id = %s for no key update", (video_id,)
        )
        video = await cur.fetchone()
        if video is None:
            raise not_found()
        version_id = None
        if body.kind == "cleaned":
            version_id = body.version_id
            if version_id is None:
                raise problem(
                    status.HTTP_409_CONFLICT, "cleaned_not_available", "Choose a saved version to share."
                )
            await queue_render(conn, video_id=video_id, version_id=version_id, preset="mp4_1080")
        if body.kind == "raw" and video["raw_uri"] is None:
            raise problem(
                status.HTTP_409_CONFLICT,
                "raw_not_available",
                "The original recording is not available to share.",
            )
        if body.visibility == "link":
            cur = await conn.execute(
                "select slug from shares where video_id = %s and visibility = 'link'"
                " and kind = %s and version_id is not distinct from %s"
                " and (expires_at is null or expires_at > now())"
                " order by created_at desc limit 1",
                (video_id, body.kind, version_id),
            )
            existing = await cur.fetchone()
            if existing is not None:
                response.status_code = status.HTTP_200_OK
                return _created(existing["slug"], kind=body.kind)

        slug = secrets.token_urlsafe(16)  # 22 chars of [A-Za-z0-9_-]
        await conn.execute(
            "insert into shares"
            " (workspace_id, video_id, version_id, slug, kind, visibility, expires_at, created_by)"
            " values (%s, %s, %s, %s, %s, %s, %s, app.uid())",
            (video["workspace_id"], video_id, version_id, slug, body.kind, body.visibility, body.expires_at),
        )
    return _created(slug, kind=body.kind)


def _created(slug: str, *, kind: ShareKind) -> ShareCreated:
    return ShareCreated(slug=slug, url=f"{get_settings().frontend_base_url.rstrip('/')}/s/{slug}", kind=kind)


@router.get("/videos/{video_id}/shares")
async def list_shares(video_id: UUID, user_id: CurrentUser) -> list[ShareLink]:
    async with tenant_tx(user_id) as conn:
        cur = await conn.execute("select id from videos where id = %s", (video_id,))
        if await cur.fetchone() is None:
            raise not_found()
        cur = await conn.execute(
            "select slug, created_at, kind, version_id from shares where video_id = %s"
            " and visibility = 'link' and (expires_at is null or expires_at > now())"
            " order by created_at desc",
            (video_id,),
        )
        rows = await cur.fetchall()
    base_url = get_settings().frontend_base_url.rstrip("/")
    return [
        ShareLink(
            slug=row["slug"],
            url=f"{base_url}/s/{row['slug']}",
            kind=row["kind"],
            version_id=str(row["version_id"]) if row["version_id"] else None,
            created_at=row["created_at"],
        )
        for row in rows
    ]


@router.get(
    "/s/{slug}",
    responses={
        status.HTTP_409_CONFLICT: {
            "model": CleanedShareUnavailable,
            "description": "the cleaned export is still rendering or failed",
        }
    },
)
async def public_share(slug: str, storage: StorageDep) -> SharePublic:
    # anonymous viewer: no tenant identity; app.resolve_share (SECURITY DEFINER) returns only playback fields
    async with anon_tx() as conn:
        cur = await conn.execute(
            """with playable as (select * from app.resolve_share(%s))
               select title, uri, poster_uri, null::text as status from playable
               union all
               select null, null, null, status from app.cleaned_share_status(%s)
               where not exists (select from playable)""",
            (slug, slug),
        )
        row = await cur.fetchone()
    if row is None:
        raise not_found("share")
    job_status = row["status"]
    if job_status is not None:
        phase: Literal["pending", "failed"] = "pending" if job_status in ("queued", "running") else "failed"
        raise ApiProblem(
            status.HTTP_409_CONFLICT,
            CleanedShareUnavailable(
                message="This cleaned video is not ready to watch yet."
                if phase == "pending"
                else "This cleaned video could not be prepared for sharing.",
                status=phase,
            ),
        )
    playback, poster = await storage.sign(row["uri"], row["poster_uri"])
    if playback is None:
        raise not_found("share")
    return SharePublic(title=row["title"], playback_url=playback, poster_url=poster)
