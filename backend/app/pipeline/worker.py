"""Run a bounded number of local outbox consumers in a worker process."""

import argparse
import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import cast
from uuid import UUID

from psycopg import OperationalError

from app.contracts.jobs import JobError, JobKind
from app.shared.config import get_settings
from app.shared.db import RELAY_ROLE, close_worker_pool, connect_as, open_worker_pool
from app.shared.db.job_relay import Delivery, claim
from app.shared.events import close_redis
from app.shared.job_state import JobFailure, finish_job, start_job
from app.shared.storage import GcsStorage, get_storage

log = logging.getLogger(__name__)
Handler = Callable[[UUID, UUID, UUID, GcsStorage], Awaitable[None]]

_POLL_SECONDS = 0.25
_RECONNECT_SECONDS = 2
_JOB_TIMEOUT_SECONDS = 1800


async def _dispatch(delivery: Delivery, handler: Handler, storage: GcsStorage) -> None:
    workspace, video, job = delivery.workspace_id, delivery.video_id, delivery.job_id
    if not await start_job(workspace, video, job):
        return

    error = None
    try:
        async with asyncio.timeout(_JOB_TIMEOUT_SECONDS):
            await handler(workspace, video, job, storage)
    except JobFailure as exc:
        error = exc.error
        log.warning("Job %s failed: %s", job, error.code)
    except TimeoutError:
        error = JobError(code="timed_out", message="The job exceeded its time limit.")
        log.warning("Job %s timed out", job)
    except OperationalError:
        # A broken database connection should leave this delivery available for redelivery.
        raise
    except Exception:
        log.exception("Unexpected failure running job %s", job)
        error = JobError(code="internal", message="The job failed unexpectedly.")
    await finish_job(workspace, video, job, error=error)


async def _wait(stop: asyncio.Event, duration: float) -> None:
    with suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), duration)


async def _consume(
    stop: asyncio.Event,
    relay_url: str,
    handlers: dict[JobKind, Handler],
    storage: GcsStorage,
) -> None:
    queues = list(handlers)
    while not stop.is_set():
        try:
            relay = await connect_as(relay_url, RELAY_ROLE)
            try:
                while not stop.is_set():
                    async with claim(relay, queues) as delivery:
                        if delivery:
                            await _dispatch(delivery, handlers[delivery.kind], storage)
                    if delivery is None:
                        await _wait(stop, _POLL_SECONDS)
            finally:
                await relay.close()
        except OperationalError:
            log.warning("Worker database connection interrupted", exc_info=True)
            await _wait(stop, _RECONNECT_SECONDS)


async def _consume_agent(stop: asyncio.Event, relay_url: str, storage: GcsStorage) -> None:
    """Agent deliveries carry a turn id in payload.job_id and have no jobs row."""
    from app.agent.run import process_turn

    queues = cast(list[JobKind], ["agent"])
    while not stop.is_set():
        try:
            relay = await connect_as(relay_url, RELAY_ROLE)
            try:
                while not stop.is_set():
                    async with claim(relay, queues) as delivery:
                        if delivery:
                            await process_turn(
                                delivery.workspace_id, delivery.video_id, delivery.job_id, storage
                            )
                    if delivery is None:
                        await _wait(stop, _POLL_SECONDS)
            finally:
                await relay.close()
        except OperationalError:
            log.warning("Agent worker database connection interrupted", exc_info=True)
            await _wait(stop, _RECONNECT_SECONDS)


async def serve(stop: asyncio.Event, handlers: dict[JobKind, Handler], slots: int = 2) -> None:
    settings = get_settings()
    if not settings.database_url_worker or not settings.database_url_relay:
        raise RuntimeError("The worker needs DATABASE_URL_WORKER and DATABASE_URL_RELAY.")
    media: dict[JobKind, Handler] = {
        queue: handler for queue, handler in handlers.items() if queue != "voice"
    }
    voice = handlers.get("voice")
    await open_worker_pool(settings.database_url_worker, max_size=(slots if media else 0) + bool(voice) + 1)
    try:
        storage = get_storage()
        async with asyncio.TaskGroup() as group:
            group.create_task(_consume_agent(stop, settings.database_url_relay, storage))
            # An export may be waiting for its version's narration audio.
            if voice is not None:
                group.create_task(_consume(stop, settings.database_url_relay, {"voice": voice}, storage))
            if media:
                for _ in range(slots):
                    group.create_task(_consume(stop, settings.database_url_relay, media, storage))
    finally:
        await close_redis()
        await close_worker_pool()


def _handlers() -> dict[JobKind, Handler]:
    from app.pipeline.upload import process_upload
    from app.renders.worker import process_render
    from app.voice.worker import process_voice

    return {"preprocess": process_upload, "render": process_render, "voice": process_voice}


async def _main(slots: int) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    await serve(stop, _handlers(), slots)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--slots",
        type=int,
        default=2,
        choices=range(1, 17),
        metavar="1–16",
        help="parallel preprocess and render jobs",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    with suppress(KeyboardInterrupt):
        asyncio.run(_main(args.slots))


if __name__ == "__main__":
    main()
