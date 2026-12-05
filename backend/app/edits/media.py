"""Capture tenant-scoped inputs before materializing playback plans with storage I/O."""

import asyncio
from dataclasses import dataclass
from uuid import UUID

from app.contracts import editdoc as e
from app.edits.playback import PlaybackContext, build_playback
from app.shared.db import Conn
from app.shared.errors import not_found
from app.shared.storage import GcsStorage


async def audio_views(conn: Conn, workspace_id: UUID, docs: list[e.EditDoc]) -> list[e.EditDocView]:
    ai_docs = [doc for doc in docs if doc.voice.mode == "ai" and doc.lines]
    audio_by_key: dict[str, e.LineAudio] = {}
    keys: dict[tuple[str, e.VoiceId], str] = {}
    if ai_docs:
        from app.voice.service import voice_key

        keys = {
            (line.text, doc.voice.voice_id): voice_key(line.text, doc.voice.voice_id)
            for doc in ai_docs
            for line in doc.lines
        }
        cur = await conn.execute(
            "select key, status, uri, dur, loudness_lufs from voice_clips "
            "where workspace_id = %s and key = any(%s)",
            (workspace_id, list(set(keys.values()))),
        )
        audio_by_key = {
            row["key"]: e.LineAudio(
                status=row["status"],
                dur=row["dur"],
                url=row["uri"] if row["status"] == "ready" else None,
                loudness_lufs=row["loudness_lufs"],
            )
            for row in await cur.fetchall()
        }

    views: list[e.EditDocView] = []
    for doc in docs:
        lines: list[e.LineView] = []
        for line in doc.lines:
            audio = None
            if doc.voice.mode == "ai":
                key = keys[(line.text, doc.voice.voice_id)]
                audio = audio_by_key.get(key) or e.LineAudio(status="pending")
            lines.append(
                e.LineView(id=line.id, clip_id=line.clip_id, offset=line.offset, text=line.text, audio=audio)
            )
        views.append(
            e.EditDocView(
                clips=doc.clips,
                lines=lines,
                voice=doc.voice,
                captions=doc.captions,
                audio=doc.audio,
                effects=doc.effects,
            )
        )
    return views


@dataclass(frozen=True)
class PlaybackInputs:
    mezz_uri: str
    context_uri: str | None
    source: e.SourceMedia
    docs: list[e.EditDocView]

    async def build(
        self,
        storage: GcsStorage,
        *,
        signed: bool = True,
    ) -> list[tuple[e.EditDocView, e.PlaybackPlan, e.MediaView]]:
        context = PlaybackContext()
        if self.context_uri:
            payload = await asyncio.to_thread(storage.download_bytes, self.context_uri)
            context = PlaybackContext.model_validate_json(payload)
        uris = list(
            dict.fromkeys(
                [
                    self.mezz_uri,
                    self.source.poster_url,
                    *(
                        line.audio.url
                        for doc in self.docs
                        for line in doc.lines
                        if line.audio and line.audio.url
                    ),
                ]
            )
        )
        urls = await storage.sign(*uris) if signed else uris
        url_of = dict(zip(uris, urls, strict=True))
        mezz_url = url_of[self.mezz_uri]
        if mezz_url is None:
            raise not_found("processed recording")
        source = self.source.model_copy(update={"poster_url": url_of[self.source.poster_url]})
        built: list[tuple[e.EditDocView, e.PlaybackPlan, e.MediaView]] = []
        for doc in self.docs:
            view = doc.model_copy(deep=True)
            for line in view.lines:
                if line.audio and line.audio.url:
                    line.audio = line.audio.model_copy(update={"url": url_of[line.audio.url]})
            plan = build_playback(
                view, mezz_url=mezz_url, context=context, loudness_lufs=source.loudness_lufs
            )
            statuses = [line.audio.status for line in view.lines if line.audio is not None]
            media = e.MediaView(
                source=source,
                voice=e.VoiceProgress(
                    lines_ready=statuses.count("ready"),
                    lines_pending=statuses.count("pending"),
                    lines_failed=statuses.count("failed"),
                ),
            )
            built.append((view, plan, media))
        return built


async def read_playback(conn: Conn, video_id: UUID, docs: list[e.EditDoc]) -> PlaybackInputs:
    cur = await conn.execute(
        """select workspace_id, mezz_uri, context_uri, poster_uri, duration_s, width, height, loudness_lufs
           from videos where id = %s""",
        (video_id,),
    )
    row = await cur.fetchone()
    if row is None or row["mezz_uri"] is None or row["duration_s"] is None:
        raise not_found("processed recording")
    source = e.SourceMedia(
        duration=row["duration_s"],
        w=row["width"],
        h=row["height"],
        poster_url=row["poster_uri"],
        loudness_lufs=row["loudness_lufs"],
    )
    views = await audio_views(conn, row["workspace_id"], docs)
    return PlaybackInputs(row["mezz_uri"], row["context_uri"], source, views)
