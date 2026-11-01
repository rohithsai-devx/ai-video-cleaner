import asyncio

from app.pipeline.media_engines import MediaEngines
from app.pipeline.relay import run_in_process
from app.providers.bundle import build
from app.providers.recorder import recorder
from app.shared import db
from app.shared.config import get_settings
from app.shared.storage import get_storage

# One worker process, every queue. The decider is a chat call, so the agent queue needs
# no local model and no Mac-only process.
QUEUES = ("pre-cpu", "post-io", "agent")


async def serve(queues: tuple[str, ...]) -> None:
    settings = get_settings()
    if not settings.database_url_worker:
        raise RuntimeError("the media worker needs DATABASE_URL_WORKER")
    storage = get_storage()
    await db.open_worker_pool(settings.database_url_worker)
    stop = asyncio.Event()
    try:
        # The bundle is HTTP for chat, vision, speech, and the yes/no decider.
        await run_in_process(
            stop,
            MediaEngines(storage, build(settings, frame_reader=storage.download_bytes, recorder=recorder())),
            storage,
            queues,
        )
    finally:
        await db.close_worker_pool()


def main() -> None:
    asyncio.run(serve(QUEUES))


if __name__ == "__main__":
    main()
