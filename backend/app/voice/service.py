"""Queue one synthesis job for each uncached narration clip."""

import hashlib
import json
from uuid import UUID

from app.contracts.editdoc import EditDoc
from app.shared.config import get_settings
from app.shared.db import Conn
from app.shared.db.outbox import enqueue_job


def voice_key(text: str, voice_id: str) -> str:
    content = json.dumps([text, voice_id, get_settings().openai_speech_model], ensure_ascii=False)
    return hashlib.sha256(content.encode()).hexdigest()


async def queue_narration(conn: Conn, *, workspace_id: UUID, video_id: UUID, doc: EditDoc) -> None:
    if doc.voice.mode != "ai":
        return
    voice_id = doc.voice.voice_id
    lines = {voice_key(line.text, voice_id): line.text for line in doc.lines}
    for key, text in sorted(lines.items()):
        cur = await conn.execute(
            """insert into voice_clips (workspace_id, key, text, voice_id)
               values (%s, %s, %s, %s)
               on conflict (workspace_id, key) do update set status = 'pending', error = null
               where voice_clips.status = 'failed'
                  or (voice_clips.job_id is null and voice_clips.status = 'pending')
               returning id""",
            (workspace_id, key, text, voice_id),
        )
        clip = await cur.fetchone()
        if clip is not None:
            job_id = await enqueue_job(
                conn, workspace_id=workspace_id, video_id=video_id, kind="voice", subject_id=video_id
            )
            await conn.execute("update voice_clips set job_id = %s where id = %s", (job_id, clip["id"]))
