"""Status moves only through ``app.runs.lifecycle``.

``handle`` returns the events to publish after the last commit. A Lost compare-and-set means another
writer moved the run first (cancel, or a duplicate delivery): the stage returns no events.

The agent stage reads its inputs in one transaction, runs inference with no connection held, then
saves the proposal and advances in a second transaction. pre-cpu and post-io are also three beats so
the engine runs with no connection held: commit the in-progress status, run the engine, commit the
result. A redelivery that finds the run already preprocessing or postprocessing runs the engine again
and overwrites the result.
Any other status returns no events and does not call the engine.

A stage that raises is moved to ``failed`` (retryable) in a fresh transaction. ``approved`` has no
edge to ``failed``, so that failure goes through ``postprocessing`` first. A fix never fails the run:
a run that raised while ``fixing`` goes back to ``awaiting_review`` on its base version.

Stages: pre-cpu (queued -> preprocessing -> agent_running), agent (agent_running -> approved only when
the run is auto and the proposal was accepted, otherwise awaiting_review), post-io
(approved -> postprocessing -> done).
"""

import dataclasses
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from app.contracts.enums import RunStatus, VoiceMode
from app.contracts.events import RunDoneEvent, RunFailedEvent, RunProposalReadyEvent
from app.contracts.pipeline import FixOptions, Issue, PreprocessResult, Proposal
from app.pipeline.engines import AgentOutput, Engines
from app.pipeline.media import RecordingTooLong
from app.providers.errors import InvalidResponse, NodeRetriesExhausted, ProviderError
from app.runs import lifecycle, review
from app.runs.checks import REVIEWER_CHECK, SOFT_CHECKS
from app.runs.lifecycle import Event, Lost, RunRef
from app.shared.config import get_settings
from app.shared.db import Conn, Queue, worker_tx
from app.shared.events import publish_all
from app.shared.storage import GcsStorage

log = logging.getLogger(__name__)

_STEP_BY_QUEUE = {"pre-cpu": "1", "agent": "3", "post-io": "4", "fix": "3"}
_PROVIDER_MESSAGES = {
    True: "The AI service couldn't complete this request. Trying again may help.",
    False: "The AI service rejected this request. Your recording is safe.",
}
_MEDIA_MESSAGE = "We couldn't read this recording's video or audio."
_TOO_LONG_MESSAGE = "This recording is too long to clean."
_DEFAULT_FAILURE_MESSAGE = "Something went wrong on our side. Trying again usually works."


class MediaStageError(Exception):
    """A media engine failed; its underlying exception stays in logs, not the API message."""

    def __init__(self, *, too_long: bool = False) -> None:
        super().__init__()
        self.too_long = too_long
        self.retryable = not too_long  # a retry cannot shorten the recording


@dataclass(frozen=True)
class Task:
    """One delivered outbox row. Built by the in-process relay now, by the Cloud Tasks handler in phase 3."""

    task_id: str
    queue: Queue
    run_id: UUID
    workspace_id: UUID
    attempt: int
    stage: str | None = None  # payload "stage"; "voice" on post-io makes review clips, otherwise render
    payload: dict[str, Any] = dataclasses.field(default_factory=dict[str, Any])  # the outbox payload


async def handle(task: Task, engines: Engines, storage: GcsStorage) -> list[Event]:
    """Run one stage and return the events to publish after the last commit."""
    stage = task.stage or task.queue
    log.info("stage start run=%s queue=%s stage=%s attempt=%s", task.run_id, task.queue, stage, task.attempt)
    started = time.monotonic()
    try:
        return await _dispatch(task, engines, storage)
    finally:
        log.info(
            "stage end run=%s queue=%s stage=%s elapsed=%.2fs",
            task.run_id,
            task.queue,
            stage,
            time.monotonic() - started,
        )


async def _dispatch(task: Task, engines: Engines, storage: GcsStorage) -> list[Event]:
    try:
        if task.queue == "pre-cpu":
            return await _preprocess(task, engines)
        if task.queue == "post-io" and task.stage == "voice":
            return await _voice_clips(task, engines)
        if task.queue == "post-io":
            return await _postprocess(task, engines, storage)
        # "agent" + stage fix: rows enqueued before fixes had their own queue.
        if task.queue == "fix" or (task.queue == "agent" and task.stage == "fix"):
            return await _fix(task, engines, storage)
        if task.queue == "agent":
            return await _agent(task, engines)
        log.info("no pipeline stage for queue %s (task %s)", task.queue, task.task_id)
        return []
    except Lost as e:
        log.info("run %s lost its compare-and-set (%s); stage exits quietly", task.run_id, e)
        return []
    except Exception as e:
        log.exception("stage %s failed for run %s", task.queue, task.run_id)
        return await _fail(task, e)


async def _gate(conn: Conn, task: Task, start: RunStatus, busy: RunStatus) -> RunRef | None:
    """The run when this stage should continue. None: drop the task, do not call the engine."""
    run = await lifecycle.load(conn, task.run_id)
    if run is None:
        log.info("run %s not visible to this workspace; task %s dropped", task.run_id, task.task_id)
        return None
    if task.attempt != run.attempt:
        log.info(
            "run %s is on attempt %s, not task attempt %s; task %s is a no-op",
            run.id,
            run.attempt,
            task.attempt,
            task.task_id,
        )
        return None
    if run.status != start and run.status != busy:
        log.info("run %s is %s, not %s; task %s is a no-op", run.id, run.status, start, task.task_id)
        return None
    return run


async def _still(conn: Conn, task: Task, busy: RunStatus) -> RunRef | None:
    """The run still in the engine's status. None: it moved (cancelled) while the engine ran."""
    run = await lifecycle.load(conn, task.run_id)
    if run is None or run.attempt != task.attempt or run.status != busy:
        log.info(
            "run %s is attempt %s status %s after the engine; task attempt %s is a no-op",
            task.run_id,
            run.attempt if run is not None else "gone",
            run.status if run is not None else "gone",
            task.attempt,
            task.task_id,
        )
        return None
    return run


# a failed stage rolled back to the status it started from; failed is reachable from all but approved
# A failed render passes through postprocessing: run_transitions has no approved -> failed.
_VIA: dict[RunStatus, RunStatus] = {"approved": "postprocessing"}


async def _fail(task: Task, exc: Exception) -> list[Event]:
    step = _STEP_BY_QUEUE.get(task.queue)
    if step is None:
        log.error("cannot map failure queue %s to a user step", task.queue)
        return []
    cause = exc.last_error if isinstance(exc, NodeRetriesExhausted) else exc
    if isinstance(cause, InvalidResponse):
        message = "The AI returned an unusable response. Try again."
    elif isinstance(exc, ProviderError):
        message = _PROVIDER_MESSAGES[exc.retryable]
    elif isinstance(exc, MediaStageError):
        message = _TOO_LONG_MESSAGE if exc.too_long else _MEDIA_MESSAGE
    else:
        message = _DEFAULT_FAILURE_MESSAGE
    err = RunFailedEvent(
        stage=step,
        message=message,
        retryable=bool(getattr(exc, "retryable", True)),
    )
    try:
        async with worker_tx(task.workspace_id) as conn:
            run = await lifecycle.load(conn, task.run_id)
            if run is None or run.status in ("done", "failed", "cancelled"):
                return []
            if run.attempt != task.attempt:
                log.info(
                    "run %s is on attempt %s, not failing task attempt %s; stale failure dropped",
                    run.id,
                    run.attempt,
                    task.attempt,
                )
                return []
            if run.status == "fixing":
                return await _fix_not_landed(conn, run, task, "failed", _FIX_FAILED)
            events: list[Event] = []
            if run.status in _VIA:
                events += await lifecycle.advance(conn, run, _VIA[run.status])
                run = dataclasses.replace(run, status=_VIA[run.status])
            events += await lifecycle.advance(conn, run, "failed", stage=run.stage, error=err)
            return [*events, ("run.failed", err)]
    except Lost:
        return []  # someone else moved it first


async def _voice_id(conn: Conn, run_id: UUID) -> str | None:
    cur = await conn.execute("select voice_id from runs where id = %s", (run_id,))
    row = await cur.fetchone()
    return None if row is None else row["voice_id"]


async def _voice(conn: Conn, run_id: UUID) -> VoiceMode:
    cur = await conn.execute("select voice from runs where id = %s", (run_id,))
    row = await cur.fetchone()
    if row is None:
        raise RuntimeError(f"run {run_id} has no voice")
    voice: VoiceMode = row["voice"]
    return voice


async def _fix_options(conn: Conn, run_id: UUID) -> FixOptions:
    cur = await conn.execute("select fix_options from runs where id = %s", (run_id,))
    row = await cur.fetchone()
    if row is None:
        raise RuntimeError(f"run {run_id} has no fix options")
    return FixOptions.model_validate(row["fix_options"] or {})


async def _raw_uri(conn: Conn, run: RunRef) -> tuple[str, list[list[float]] | None]:
    cur = await conn.execute("select raw_uri, self_spans from videos where id = %s", (run.video_id,))
    row = await cur.fetchone()
    if row is None or row["raw_uri"] is None:
        raise RuntimeError(f"video {run.video_id} has no raw upload")
    spans = row["self_spans"]
    return str(row["raw_uri"]), spans if spans else None


async def _preprocess(task: Task, engines: Engines) -> list[Event]:
    async with worker_tx(task.workspace_id) as conn:
        run = await _gate(conn, task, "queued", "preprocessing")
        if run is None:
            return []
        raw_uri, self_spans = await _raw_uri(conn, run)
        events: list[Event] = []
        if run.status == "queued":
            events = await lifecycle.advance(conn, run, "preprocessing", stage="preprocess")
            run = dataclasses.replace(run, status="preprocessing", stage="preprocess")
    # Beat 2. The status commit has landed, so ffmpeg holds no run-row lock and no connection.
    try:
        pre = await engines.preprocess(run, raw_uri, self_spans=self_spans)
    except (OSError, RecordingTooLong, RuntimeError) as exc:
        raise MediaStageError(too_long=isinstance(exc, RecordingTooLong)) from exc
    async with worker_tx(task.workspace_id) as conn:
        run = await _still(conn, task, "preprocessing")
        if run is None:
            return []
        await conn.execute(
            "update runs set pre = %s where id = %s", (Jsonb(pre.model_dump(mode="json")), run.id)
        )
        await conn.execute("update videos set duration_s = %s where id = %s", (pre.duration, run.video_id))
        if not pre.words:
            # No speech to keep: the script comes from the video, so the run narrates with AI voice.
            await conn.execute(
                "update runs set voice = 'ai', voice_id = coalesce(voice_id, %s)"
                " where id = %s and voice = 'original'",
                (get_settings().openai_speech_voice, run.id),
            )
        events += await lifecycle.advance(conn, run, "agent_running", stage="agent")
    return events


async def _pre_result(conn: Conn, run_id: UUID) -> PreprocessResult:
    cur = await conn.execute("select pre from runs where id = %s", (run_id,))
    row = await cur.fetchone()
    if row is None or not row["pre"]:
        raise RuntimeError(f"run {run_id} has no preprocess result")
    return PreprocessResult.model_validate(row["pre"])


async def _agent(task: Task, engines: Engines) -> list[Event]:
    """Read inputs, run inference outside a transaction, then commit only if the task is still current."""
    async with worker_tx(task.workspace_id) as conn:
        run = await _gate(conn, task, "agent_running", "agent_running")
        if run is None:
            return []
        pre = await _pre_result(conn, run.id)
        voice = await _voice(conn, run.id)
        voice_id = await _voice_id(conn, run.id)
        fix_options = await _fix_options(conn, run.id)

    out = await engines.propose(run, pre, voice=voice, fix_options=fix_options, voice_id=voice_id)

    async with worker_tx(task.workspace_id) as conn:
        run = await _still(conn, task, "agent_running")
        if run is None:
            return []
        return await _save_agent_output(conn, run, out, voice=voice)


async def _save_agent_output(
    conn: Conn, run: RunRef, out: AgentOutput, *, voice: VoiceMode = "original"
) -> list[Event]:
    # v1 is idempotent: a replayed agent task re-saves it as a no-op
    await conn.execute(
        "insert into proposals (workspace_id, run_id, version, source, origin, script, edit_plan,"
        " seg_contexts, transcript_ctx, checks, spots)"
        " values (%s, %s, 1, 'agent', 'agent', %s, %s, %s, %s, %s, %s)"
        " on conflict do nothing",
        (
            run.workspace_id,
            run.id,
            Jsonb(out.script.model_dump(mode="json")),
            Jsonb(out.edit_plan.model_dump(mode="json")),
            Jsonb([s.model_dump(mode="json") for s in out.seg_contexts]),
            Jsonb(out.transcript_ctx.model_dump(mode="json")),
            Jsonb([c.model_dump(mode="json") for c in out.checks]),
            Jsonb(
                [
                    spot.model_copy(update={"chosen_fix_id": None, "chosen_by": None}).model_dump(mode="json")
                    for spot in out.spots
                ]
            ),
        ),
    )
    flags = list(out.flags)
    # Same transaction as the proposal: the summary is part of what this stage produced, and a
    # replayed task re-seeds it from this row, so it is never paid for twice.
    await conn.execute(
        "update runs set flags = %s, summary = %s where id = %s", (Jsonb(flags), out.summary, run.id)
    )
    approved = run.mode == "auto" and out.accepted and not out.spots
    events: list[Event] = [
        ("run.proposal_ready", RunProposalReadyEvent(version=1, flags=flags, auto_approved=approved))
    ]
    if approved:
        events += await lifecycle.advance(conn, run, "approved", stage="approved")
    else:
        events += await lifecycle.advance(conn, run, "awaiting_review", stage="review")
        if voice == "ai":  # auto-approved runs skip it: render makes the clips
            await review.enqueue_voice(conn, run, 1)
    return events


_FIX_FAILED = "Fix with AI couldn't improve this version, so nothing changed. You can try again."
_FIX_DROPPED = (
    "This version changed while Fix with AI was working, so its result was set aside. You can try again."
)
_FIX_LANDED = "Fix with AI made a new version. You can undo it."


async def _set_last_fix(
    conn: Conn,
    run: RunRef,
    status: str,
    base_version: int,
    message: str,
    version: int | None = None,
    *,
    widened: list[str] | None = None,
) -> None:
    last_fix: dict[str, Any] = {
        "status": status,
        "base_version": base_version,
        "message": message,
        "at": datetime.now(UTC).isoformat(),
    }
    if version is not None:
        last_fix["version"] = version
    if widened:
        last_fix["widened"] = widened
    log.info("fix outcome run=%s status=%s base_version=%s version=%s", run.id, status, base_version, version)
    await conn.execute("update runs set last_fix = %s where id = %s", (Jsonb(last_fix), run.id))


async def _fix_not_landed(conn: Conn, run: RunRef, task: Task, status: str, message: str) -> list[Event]:
    """fixing -> awaiting_review on the base version, with the outcome stored for a reload."""
    await _set_last_fix(conn, run, status, int(task.payload.get("base_version", 0)), message)
    events = await lifecycle.advance(conn, run, "awaiting_review", stage="review")
    if status == "dropped":
        return events
    return [("run.fix_failed", RunFailedEvent(stage="fix", message=message, retryable=True)), *events]


def _fix_flags(out: AgentOutput, saved: Proposal) -> list[str]:
    """The fix output's flags; ``max_attempts`` only while a hard check still fails."""
    hard_failing = any(
        not check.passed and check.name != REVIEWER_CHECK and check.name not in SOFT_CHECKS
        for check in saved.checks
    )
    return [flag for flag in out.flags if flag != "max_attempts" or hard_failing]


async def _fix(task: Task, engines: Engines, storage: GcsStorage) -> list[Event]:
    """Fix with AI: fixing -> awaiting_review with version n+1, or n unchanged.

    Same three beats as the agent stage: read in one transaction, run the graph with no connection
    held, save and advance in a second. Any failure keeps the base version and reports a plain error;
    one that raises (a terminal provider error, save_fix, recheck) does so through ``_fail``.
    """
    base_version = int(task.payload.get("base_version", 0))
    async with worker_tx(task.workspace_id) as conn:
        run = await _gate(conn, task, "fixing", "fixing")
        if run is None:
            return []
        latest = await review.latest(conn, run)
        if latest is None or latest[1].version != base_version:
            # A fix whose base is no longer the latest is dropped.
            return await _fix_not_landed(conn, run, task, "dropped", _FIX_DROPPED)
        base = latest[1]
        pre = await _pre_result(conn, run.id)
        voice = await _voice(conn, run.id)
        voice_id = await _voice_id(conn, run.id)
        fix_options = await _fix_options(conn, run.id)
        running = await lifecycle.mark_fix_running(conn, run)
    # Committed: the viewer sees "Rewriting" while the graph runs (best effort, like progress).
    await publish_all(run.id, running)
    issues: list[Issue] = []
    try:
        issues = review.fix_issues(base, task.payload, pre.duration)
        out = await engines.fix(
            run, pre, base, issues, voice=voice, fix_options=fix_options, voice_id=voice_id
        )
        failure = None
    except ProviderError as exc:
        if not exc.retryable:
            raise  # terminal: _fail moves fixing -> awaiting_review
        out, failure = None, exc
    except Exception as exc:  # noqa: BLE001 - a failed fix keeps the base version
        log.warning("fix failed for run %s (task %s)", task.run_id, task.task_id, exc_info=True)
        out, failure = None, exc
    async with worker_tx(task.workspace_id) as conn:
        run = await _still(conn, task, "fixing")
        if run is None:
            return []
        if out is not None and failure is None:
            saved = await review.save_fix(conn, run, base, out, issues, storage=storage)
            if saved is not None:
                flags = _fix_flags(out, saved)
                await conn.execute("update runs set flags = %s where id = %s", (Jsonb(flags), run.id))
                await _set_last_fix(
                    conn, run, "landed", base_version, _FIX_LANDED, saved.version, widened=out.widened
                )
                events = await lifecycle.advance(conn, run, "awaiting_review", stage="review")
                if voice == "ai":
                    await review.enqueue_voice(conn, run, saved.version)
                return [
                    (
                        "run.proposal_ready",
                        RunProposalReadyEvent(version=saved.version, flags=flags, auto_approved=False),
                    ),
                    *events,
                ]
        return await _fix_not_landed(conn, run, task, "failed", _FIX_FAILED)


async def _voice_clips(task: Task, engines: Engines) -> list[Event]:
    """Review clips for the latest version, also while a fix runs (the preview keeps playing it).

    Never fails the run: render makes any clip still missing.
    """
    try:
        async with worker_tx(task.workspace_id) as conn:
            run = await lifecycle.load(conn, task.run_id)
            if run is None or run.attempt != task.attempt or run.status not in ("awaiting_review", "fixing"):
                return []
            if await _voice(conn, run.id) != "ai":
                return []
            proposal = await _latest_proposal(conn, run)
            voice_id = await _voice_id(conn, run.id)
        await engines.voice(run, proposal, voice_id=voice_id)  # no connection held during TTS
    except Exception:
        log.exception(
            "voice clips failed for run %s (task %s); render will make them", task.run_id, task.task_id
        )
    return []


async def _latest_proposal(conn: Conn, run: RunRef) -> Proposal:
    latest = await review.latest(conn, run)
    if latest is None:
        raise RuntimeError(f"run {run.id} has no proposal to render")
    return latest[1]


async def _postprocess(task: Task, engines: Engines, storage: GcsStorage) -> list[Event]:
    async with worker_tx(task.workspace_id) as conn:
        run = await _gate(conn, task, "approved", "postprocessing")
        if run is None:
            return []
        proposal = await _latest_proposal(conn, run)
        segments = (await _pre_result(conn, run.id)).segments
        voice = await _voice(conn, run.id)
        voice_id = await _voice_id(conn, run.id)
        events: list[Event] = []
        if run.status == "approved":
            events = await lifecycle.advance(conn, run, "postprocessing", stage="render")
            run = dataclasses.replace(run, status="postprocessing", stage="render")
    # Beat 2. Same rule as preprocess: render (ffmpeg) runs with no connection held.
    output_uri = storage.output_uri(run.id, proposal.version)
    try:
        await engines.render(run, proposal, output_uri, voice=voice, voice_id=voice_id, segments=segments)
    except (OSError, RecordingTooLong, RuntimeError) as exc:
        raise MediaStageError(too_long=isinstance(exc, RecordingTooLong)) from exc
    async with worker_tx(task.workspace_id) as conn:
        run = await _still(conn, task, "postprocessing")
        if run is None:
            return []
        events += await lifecycle.advance(conn, run, "done", stage="publish", output_uri=output_uri)
        (url,) = await storage.sign(output_uri)
        if url is None:
            raise RuntimeError(f"output object missing after render: {output_uri}")
        events.append(("run.done", RunDoneEvent(video_id=str(run.video_id), output_uri=url)))
    return events
