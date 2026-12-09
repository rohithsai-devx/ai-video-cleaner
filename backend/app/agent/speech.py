"""Real narration length for speak_test, cached on the same clip key as the voice worker."""

from uuid import UUID

from app.providers import Call, build
from app.providers.recorder import recorder
from app.shared.config import get_settings
from app.shared.db import worker_tx
from app.shared.storage import GcsStorage
from app.voice.service import voice_key


async def spoken_duration(
    workspace_id: UUID, video_id: UUID, text: str, voice_id: str, storage: GcsStorage
) -> float:
    key = voice_key(text, voice_id)
    async with worker_tx(workspace_id) as conn:
        row = await (
            await conn.execute(
                "select dur from voice_clips where workspace_id = %s and key = %s and status = 'ready'",
                (workspace_id, key),
            )
        ).fetchone()
    if row is not None and row["dur"] is not None:
        return float(row["dur"])
    call = Call(workspace_id=str(workspace_id), video_id=str(video_id), stage="tts")
    spoken = build(get_settings(), recorder=recorder()).synthesize(call, text, voice_id)
    uri = storage.voice_uri(workspace_id, key)
    await storage.put(uri, spoken.audio, "audio/wav")
    async with worker_tx(workspace_id) as conn:
        await conn.execute(
            """insert into voice_clips (workspace_id, key, text, voice_id, status, uri, dur)
               values (%s, %s, %s, %s, 'ready', %s, %s)
               on conflict (workspace_id, key) do update
                 set status = 'ready', uri = excluded.uri, dur = excluded.dur, error = null
               where voice_clips.status <> 'ready'""",
            (workspace_id, key, text, voice_id, uri, spoken.duration_s),
        )
    return spoken.duration_s
