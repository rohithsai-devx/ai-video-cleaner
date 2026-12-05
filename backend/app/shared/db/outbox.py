"""Queue enqueues as outbox rows, written in the caller's transaction alongside the state change."""

import hashlib
from typing import Any, Literal
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from app.contracts.jobs import JobKind
from app.shared.db.pool import Conn

Queue = Literal["preprocess", "agent", "voice", "render"]


def task_id(entity_id: UUID, stage: str, attempt: int) -> str:
    """sha256(entity_id:stage:attempt), also the Cloud Tasks task id."""
    return hashlib.sha256(f"{entity_id}:{stage}:{attempt}".encode()).hexdigest()


async def enqueue(
    conn: Conn,
    *,
    workspace_id: UUID,
    video_id: UUID,
    entity_id: UUID,
    queue: Queue,
    stage: str,
    attempt: int,
    payload: dict[str, Any],
) -> str:
    """Insert the outbox row (idempotent on task_id) and return the task id."""
    tid = task_id(entity_id, stage, attempt)
    await conn.execute(
        "insert into outbox (workspace_id, video_id, queue, task_id, payload)"
        " values (%s, %s, %s, %s, %s) on conflict do nothing",
        (workspace_id, video_id, queue, tid, Jsonb(payload)),
    )
    return tid


async def enqueue_job(
    conn: Conn,
    *,
    workspace_id: UUID,
    video_id: UUID,
    kind: JobKind,
    subject_id: UUID,
    job_id: UUID | None = None,
    cancellable: bool = True,
) -> UUID:
    """Create the job and its delivery in the caller's transaction."""
    jid = job_id or uuid4()
    await conn.execute(
        "insert into jobs (id, workspace_id, video_id, kind, subject_id, cancellable)"
        " values (%s, %s, %s, %s, %s, %s)",
        (jid, workspace_id, video_id, kind, subject_id, cancellable),
    )
    await enqueue(
        conn,
        workspace_id=workspace_id,
        video_id=video_id,
        entity_id=jid,
        queue=kind,
        stage=kind,
        attempt=1,
        payload={"job_id": str(jid)},
    )
    return jid
