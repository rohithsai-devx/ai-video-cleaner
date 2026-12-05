"""Claim one outbox row per worker slot using a session advisory lock."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from app.contracts.jobs import JobKind
from app.shared.db.pool import Conn

_LOCK_NAMESPACE = 1 << 62


@dataclass(frozen=True)
class Delivery:
    id: int
    workspace_id: UUID
    video_id: UUID
    kind: JobKind
    job_id: UUID


@asynccontextmanager
async def claim(relay: Conn, queues: list[JobKind]) -> AsyncIterator[Delivery | None]:
    delivery = None
    lock: int | None = None
    try:
        async with relay.transaction():
            cursor = 0
            while delivery is None:
                cur = await relay.execute(
                    "select id, workspace_id, video_id, queue, payload from outbox"
                    " where sent_at is null and id > %s and queue = any(%s)"
                    " order by id limit 32 for update skip locked",
                    (cursor, queues),
                )
                batch = await cur.fetchall()
                for row in batch:
                    cursor = row["id"]
                    candidate = _LOCK_NAMESPACE + cursor
                    cur = await relay.execute("select pg_try_advisory_lock(%s) as locked", (candidate,))
                    locked = await cur.fetchone()
                    if locked and locked["locked"]:
                        lock = candidate
                        delivery = Delivery(
                            cursor,
                            row["workspace_id"],
                            row["video_id"],
                            row["queue"],
                            UUID(row["payload"]["job_id"]),
                        )
                        break
                if len(batch) < 32:
                    break
        yield delivery
        if delivery:
            await relay.execute(
                "update outbox set sent_at = now(), tries = tries + 1 where id = %s",
                (delivery.id,),
            )
    finally:
        if lock is not None and not relay.closed:
            await relay.execute("select pg_advisory_unlock(%s)", (lock,))
