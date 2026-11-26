import asyncio

from app.pipeline.engines import Engines
from app.pipeline.media_engines import MediaEngines
from app.pipeline.relay import run_in_process
from app.providers.bundle import build
from app.providers.recorder import recorder
from app.shared import db
from app.shared.config import get_settings
from app.shared.storage import GcsStorage, get_storage

# One worker process, every queue. The decider is a chat call, so the agent queue needs
# no local model and no Mac-only process. Fix with AI drains in its own loop, so a fix starts while
# another run's agent stage (minutes) holds the main loop.
QUEUES = ("pre-cpu", "post-io", "agent")
FIX_QUEUES = ("fix",)
LOOPS = (QUEUES, FIX_QUEUES)


async def drain(
    stop: asyncio.Event,
    engines: Engines,
    storage: GcsStorage,
    loops: tuple[tuple[str, ...], ...] = LOOPS,
) -> None:
    """One relay loop per queue group, run concurrently until ``stop`` is set."""
    await asyncio.gather(*(run_in_process(stop, engines, storage, queues) for queues in loops))


async def serve(loops: tuple[tuple[str, ...], ...] = LOOPS) -> None:
    settings = get_settings()
    if not settings.database_url_worker:
        raise RuntimeError("the media worker needs DATABASE_URL_WORKER")
    storage = get_storage()
    await db.open_worker_pool(settings.database_url_worker)
    stop = asyncio.Event()
    try:
        # The bundle is HTTP for chat, vision, speech, and the yes/no decider.
        reviewer_settings = settings.model_copy(update={"openai_chat_model": settings.reviewer_model})
        engines = MediaEngines(
            storage,
            build(settings, frame_reader=storage.download_bytes, recorder=recorder()),
            reviewer=build(reviewer_settings, frame_reader=storage.download_bytes, recorder=recorder()),
        )
        await drain(stop, engines, storage, loops)
    finally:
        await db.close_worker_pool()


def main() -> None:
    asyncio.run(serve())


if __name__ == "__main__":
    main()
