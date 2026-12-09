"""Run one editor turn. Preprocess seeds the draft; this job is what marks the video ready."""

import asyncio
import json
import logging
import queue
import tempfile
import threading
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from psycopg import OperationalError
from psycopg.types.json import Jsonb

from app.agent.factory import TurnContext, build_editor_agent
from app.agent.files import ContextFiles
from app.agent.prompt import render_user_turn
from app.agent.speech import spoken_duration
from app.agent.stills import contact_sheet, output_frame
from app.agent.tools import EditorDeps, FocusEvent, Utterance
from app.agent.turn_gate import TurnGate
from app.agent.vision import VisionDeps
from app.chats.schemas import (
    AssistantData,
    DraftChangeData,
    ErrorData,
    ItemSelection,
    PhaseData,
    PhaseEvent,
    ResultData,
    SubagentData,
    TextDeltaData,
    TextDeltaEvent,
    ToolResultData,
    ToolUseData,
    UiFocusData,
)
from app.chats.service import append_event, list_events
from app.contracts.errors import InvalidOp
from app.edits.schemas import DraftPatch, DraftPatched, StaleRev
from app.edits.service import StaleDraft, get_draft, patch_draft, save_agent_version
from app.providers.chat import chat_model
from app.providers.errors import ProviderError
from app.shared import db, events
from app.shared.config import get_settings
from app.shared.db import worker_tx
from app.shared.errors import ApiProblem
from app.shared.job_state import as_job
from app.shared.storage import GcsStorage
from app.videos.schemas import DraftChangedData, VideoStatusData

log = logging.getLogger(__name__)

_LIMIT = 60
_TURN_SECONDS = 600
_SLOW_SECONDS = 20
_LABELS = {
    "get_draft": "Read the draft",
    "apply_ops": "Update the draft",
    "check_draft": "Check the draft",
    "look": "Look at the edit",
    "list_voices": "List voices",
    "speak_test": "Test a line",
    "map_time": "Map a time",
    "find_speech": "Find speech",
    "focus": "Point at the edit",
    "job_status": "Check a job",
    "cancel_job": "Cancel a job",
    "task": "Ask vision",
    "read_file": "Read context",
}


def turn_should_stop(stopped: bool, usd: float, cap: float) -> bool:
    """The stream loop and the gate share this. A turn ends once the cap is crossed."""
    return stopped or usd >= cap


async def publish_stream_event(
    event: dict[str, Any],
    *,
    chat_id: UUID,
    turn_id: UUID,
    spent: dict[str, float],
    usd_per_million: float,
    model_name: str,
    record: Callable[[str, int, float], Coroutine[object, object, None]],
    save: Callable[[str, Any], Coroutine[object, object, None]],
    phase: Callable[[str], Coroutine[object, object, None]],
    final_box: list[str],
) -> None:
    """Publish one agent event as it arrives. Text is live-only. Tool steps are saved."""
    nested = str((event.get("metadata") or {}).get("langgraph_checkpoint_ns") or "")
    if "|" in nested:
        return
    kind = str(event.get("event") or "")
    raw = event.get("data")
    data: dict[str, Any] = raw if isinstance(raw, dict) else {}
    if kind == "on_chat_model_stream":
        delta = _text(getattr(data.get("chunk"), "content", ""))
        if delta:
            await events.publish_chat(
                chat_id,
                TextDeltaEvent(
                    seq=None,
                    chat_id=str(chat_id),
                    turn_id=str(turn_id),
                    at=datetime.now(UTC),
                    type="text_delta",
                    data=TextDeltaData(delta=delta),
                ),
            )
    elif kind == "on_chat_model_end":
        output = data.get("output")
        usage = getattr(output, "usage_metadata", None) or {}
        added = int(usage.get("total_tokens") or 0)
        if added:
            cost = added / 1_000_000 * usd_per_million
            spent["tokens"] = spent.get("tokens", 0) + added
            spent["usd"] = spent.get("usd", 0.0) + cost
            await record(model_name, added, cost)
        text = _text(getattr(output, "content", ""))
        if text and not getattr(output, "tool_calls", None):
            final_box[0] = text
    elif kind == "on_tool_start":
        name = str(event.get("name") or "")
        raw_args = data.get("input")
        args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
        await phase("running-tool")
        await save(
            "tool_use",
            ToolUseData(
                call_id=str(event.get("run_id") or ""),
                tool=name,
                label=_LABELS.get(name, name),
                input=args,
            ),
        )
        if name == "task":
            await save(
                "subagent",
                SubagentData(
                    name=str(args.get("subagent_type") or "vision"),
                    status="running",
                    question=str(args.get("description") or ""),
                ),
            )
    elif kind == "on_tool_end":
        output = data.get("output")
        summary = _text(getattr(output, "content", output))[:500]
        frames_out = None
        if isinstance(output, list) and all(isinstance(item, str) for item in output):
            frames_out = list(output)
        await save(
            "tool_result",
            ToolResultData(
                call_id=str(event.get("run_id") or ""),
                ok="error" not in summary.casefold(),
                summary=summary,
                frames=frames_out,
            ),
        )
        if str(event.get("name") or "") == "task":
            await save(
                "subagent",
                SubagentData(name="vision", status="done", question="", answer=summary),
            )
        await phase("thinking")


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "".join(parts)
    return ""


def _history(rows: list[Any], plan: Any) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for event in rows:
        if event.type == "user":
            messages.append(
                {
                    "role": "user",
                    "content": render_user_turn(
                        event.data.text, list(event.data.mentions), event.data.view, plan
                    ),
                }
            )
        elif event.type == "assistant":
            messages.append({"role": "assistant", "content": event.data.text})
        elif event.type == "tool_result":
            messages.append({"role": "user", "content": f"{event.data.summary}"})
        elif event.type == "draft_change":
            messages.append({"role": "user", "content": f"Draft is now rev {event.data.rev_after}."})
    return messages


async def _record_model(
    url: str | None,
    workspace_id: UUID,
    video_id: UUID,
    model_name: str,
    tokens: int,
    cost: float,
) -> None:
    if not url or tokens <= 0:
        return
    try:
        async with await db.connect_as(url, db.WORKER_ROLE) as conn, conn.transaction():
            await conn.execute("select set_config('app.workspace_id', %s, true)", (str(workspace_id),))
            await conn.execute(
                """insert into provider_calls
                   (workspace_id, video_id, stage, provider, model, units, cost_usd, ok)
                   values (%s, %s, 'agent', 'chat', %s, %s, %s, true)""",
                (workspace_id, video_id, model_name, tokens, round(cost, 5)),
            )
    except Exception:
        log.warning("could not record the editor model call for video %s", video_id, exc_info=True)


async def run_model(
    workspace_id: UUID,
    video_id: UUID,
    chat_id: UUID,
    turn_id: UUID,
    storage: GcsStorage,
    spent: dict[str, float] | None = None,
) -> tuple[str, int, float]:
    """Invoke the editor. A steer that arrives after this call is on the next turn.

    `spent` collects tokens and dollars as model calls finish, so a turn that fails part way can still
    report what it used."""
    loop = asyncio.get_running_loop()

    def wait[T](work: Callable[[], Coroutine[object, object, T]]) -> T:
        return asyncio.run_coroutine_threadsafe(work(), loop).result()

    index_text = (await asyncio.to_thread(storage.download_bytes, storage.context_uri(video_id))).decode()
    index = json.loads(index_text)
    try:
        notes_text = (await asyncio.to_thread(storage.download_bytes, storage.notes_uri(video_id))).decode()
    except Exception:  # noqa: BLE001 - a missing notes file is an empty cache
        notes_text = "{}"
    notes = {"text": notes_text}
    async with worker_tx(workspace_id) as conn:
        video = await (
            await conn.execute("select intent, settings from videos where id = %s", (video_id,))
        ).fetchone()
        saved = await list_events(conn, chat_id, 0)
    assert video is not None
    from app.contracts.preferences import Preferences

    prefs = Preferences.model_validate(video["settings"])
    budget = [_LIMIT]

    def tick() -> None:
        if budget[0] <= 0:
            raise ValueError("This turn already used 60 tool calls.")
        budget[0] -= 1

    async def view():
        async with worker_tx(workspace_id) as conn:
            snapshot = await get_draft(conn, video_id)
        return await snapshot.build(storage)

    async def apply(patch: DraftPatch) -> DraftPatched | StaleRev | InvalidOp:
        change = None
        async with worker_tx(workspace_id) as conn:
            try:
                snapshot = await patch_draft(conn, video_id, patch, by="agent", turn_id=turn_id)
            except StaleDraft as exc:
                body = (await exc.problem(storage)).body
                if not isinstance(body, StaleRev):
                    raise exc
                return body
            except ApiProblem as exc:
                if isinstance(exc.body, InvalidOp):
                    return exc.body
                raise
            if not patch.dry_run:
                change = await append_event(
                    conn,
                    workspace_id=workspace_id,
                    chat_id=chat_id,
                    video_id=video_id,
                    turn_id=turn_id,
                    type="draft_change",
                    data=DraftChangeData(
                        rev_before=patch.base_rev,
                        rev_after=snapshot.rev,
                        ops=patch.ops,
                        changed=snapshot.changed,
                    ),
                )
        if change is not None:
            await events.publish_chat(chat_id, change)
        return await snapshot.build(storage)

    async def focus(event: FocusEvent) -> None:
        selection = None
        if event.selection is not None:
            selection = ItemSelection.model_validate(
                {"kind": event.selection.kind, "ids": event.selection.ids}
            )
        async with worker_tx(workspace_id) as conn:
            saved_event = await append_event(
                conn,
                workspace_id=workspace_id,
                chat_id=chat_id,
                video_id=video_id,
                turn_id=turn_id,
                type="ui_focus",
                data=UiFocusData(out_t=event.out_t, selection=selection, label=event.label[:120]),
            )
        await events.publish_chat(chat_id, saved_event)

    async def job(job_id: str) -> dict[str, object]:
        deadline = perf_counter() + _SLOW_SECONDS
        previous: tuple[str, int] | None = None
        row: Any = None
        while True:
            async with worker_tx(workspace_id) as conn:
                row = await (
                    await conn.execute("select * from jobs where id = %s", (UUID(job_id),))
                ).fetchone()
            if row is None:
                raise ValueError("unknown job")
            signature = (str(row["status"]), int(row["pct"]))
            if previous is None:
                previous = signature
                if row["status"] != "running":
                    break
            elif signature != previous or row["status"] != "running":
                break
            if perf_counter() >= deadline:
                break
            await asyncio.sleep(0.4)
        body: dict[str, object] = as_job(row).model_dump(mode="json")
        if row["result"] is not None:
            body["result"] = row["result"]
        return body

    async def cancel(job_id: str):
        async with worker_tx(workspace_id) as conn:
            row = await (
                await conn.execute("select * from jobs where id = %s for update", (UUID(job_id),))
            ).fetchone()
            if row is None:
                raise ValueError("unknown job")
            current = as_job(row)
            if current.status == "cancelled":
                return current
            if not current.cancellable or current.status not in ("queued", "running"):
                return "not_cancellable"
            updated = await (
                await conn.execute(
                    """update jobs set status = 'cancelled', cancellable = false, finished_at = now()
                       where id = %s returning *""",
                    (row["id"],),
                )
            ).fetchone()
        assert updated is not None
        task = pending_tools.get(str(row["id"]))
        if task is not None:
            task.cancel()
        cancelled = as_job(updated)
        await events.publish(video_id, "job.updated", cancelled)
        return cancelled

    pending_tools: dict[str, asyncio.Task[Any]] = {}
    held: dict[str, bytes] = {}
    scratch: list[tempfile.TemporaryDirectory[str]] = []

    def frames(name: str) -> bytes | None:
        if name in held:
            return held[name]
        meta = (index.get("frames") or {}).get(name)
        uri = meta.get("path") if isinstance(meta, dict) else None
        if not isinstance(uri, str):
            return None
        try:
            return storage.download_bytes(uri)
        except Exception:  # noqa: BLE001 - a missing frame is an absent file
            return None

    async def mezz() -> Path:
        if scratch:
            return Path(scratch[0].name) / "mezz.mp4"
        async with worker_tx(workspace_id) as conn:
            row = await (
                await conn.execute("select mezz_uri from videos where id = %s", (video_id,))
            ).fetchone()
        if row is None or not row["mezz_uri"]:
            raise ValueError("the recording has no picture yet")
        directory = tempfile.TemporaryDirectory()
        path = Path(directory.name) / "mezz.mp4"
        path.write_bytes(await asyncio.to_thread(storage.download_bytes, row["mezz_uri"]))
        scratch.append(directory)
        return path

    def sample(start: float, end: float, fps: float) -> list[str]:
        tick()
        ordered = sorted(
            (
                (name, float(meta["t"]))
                for name, meta in (index.get("frames") or {}).items()
                if isinstance(meta, dict) and "t" in meta
            ),
            key=lambda item: item[1],
        )
        chosen: list[str] = []
        nxt = start
        for name, t in ordered:
            if start <= t <= end and t + 1e-9 >= nxt:
                chosen.append(str(name))
                nxt = t + 1 / fps
        return chosen

    async def filmstrip(start: float, end: float, count: int) -> str:
        names = sample(start, end, max(count / max(end - start, 0.25), 0.1))
        if len(names) > count:
            step = (len(names) - 1) / (count - 1) if count > 1 else 1
            names = [names[round(i * step)] for i in range(count)]
        frames_index = index.get("frames") or {}
        tiles: list[tuple[bytes, str]] = []
        for name in names:
            image = frames(name)
            meta = frames_index.get(name)
            if image is None or not isinstance(meta, dict):
                continue
            tiles.append((image, f"{float(meta['t']):.1f}s"))
        if not tiles:
            raise ValueError("no frames in that source range")
        held["_strip"] = await contact_sheet(tiles)
        return "Read /context/frames/_strip.jpg. Tiles at " + ", ".join(label for _image, label in tiles)

    def save_note(start: float, end: float, answer: str) -> None:
        tick()
        doc = json.loads(notes["text"] or "{}")
        doc[f"{start:.3f}-{end:.3f}"] = answer
        notes["text"] = json.dumps(doc)
        storage.put_bytes(storage.notes_uri(video_id), notes["text"].encode(), "application/json")

    async def publish_frames(images: list[bytes]) -> list[str]:
        urls: list[str] = []
        for image in images:
            uri = storage.look_uri(video_id, uuid4().hex)
            await storage.put(uri, image, "image/jpeg")
            signed = await storage.sign(uri)
            if not signed or signed[0] is None:
                raise ValueError("could not publish the frame")
            urls.append(signed[0])
        return urls

    async def render_look(times: list[float], sheet: bool) -> list[str]:
        draft = await view()
        path = await mezz()
        grabbed = [(await output_frame(path, draft.playback, out_t), f"{out_t:.1f}s") for out_t in times]
        if sheet:
            return await publish_frames([await contact_sheet(grabbed)])
        return await publish_frames([image for image, _label in grabbed])

    async def open_agent_job() -> UUID:
        async with worker_tx(workspace_id) as conn:
            row = await (
                await conn.execute(
                    """insert into jobs (workspace_id, video_id, kind, subject_id, status, pct, cancellable)
                       values (%s, %s, 'agent', %s, 'running', 10, true) returning *""",
                    (workspace_id, video_id, turn_id),
                )
            ).fetchone()
        assert row is not None
        await events.publish(video_id, "job.updated", as_job(row))
        return row["id"]

    async def store_job(job_id: UUID, result: object, error: str | None) -> None:
        async with worker_tx(workspace_id) as conn:
            row = await (
                await conn.execute(
                    """update jobs set status = %s, pct = 100, cancellable = false, finished_at = now(),
                              result = %s, error = %s
                       where id = %s and status = 'running' returning *""",
                    (
                        "failed" if error else "done",
                        None if error or result is None else Jsonb(result),
                        Jsonb({"code": "cancelled" if error == "cancelled" else "internal", "message": error})
                        if error
                        else None,
                        job_id,
                    ),
                )
            ).fetchone()
        if row is not None:
            await events.publish(video_id, "job.updated", as_job(row))

    async def handoff[T](work: Callable[[], Coroutine[object, object, T]]) -> T | dict[str, object]:
        task: asyncio.Task[T] = asyncio.create_task(work())
        try:
            return await asyncio.wait_for(asyncio.shield(task), _SLOW_SECONDS)
        except TimeoutError:
            job_id = await open_agent_job()
            pending_tools[str(job_id)] = task

            async def finish() -> None:
                try:
                    result = await task
                    await store_job(job_id, result, None)
                except asyncio.CancelledError:
                    await store_job(job_id, None, "cancelled")
                except Exception as exc:
                    await store_job(job_id, None, str(exc))
                finally:
                    pending_tools.pop(str(job_id), None)

            asyncio.create_task(finish())
            running: dict[str, object] = {"job_id": str(job_id), "status": "running"}
            return running

    def _slice(start: float, end: float) -> dict[str, object]:
        def overlaps(item: object) -> bool:
            if not isinstance(item, dict):
                return False
            origin = float(item.get("start", item.get("t", -1)) or -1)
            finish = float(item.get("end", origin) or origin)
            return finish > start and origin < end

        clicks = [
            click
            for click in index.get("clicks") or []
            if isinstance(click, dict) and start <= float(click.get("t") or -1) < end
        ]
        return {
            "timeline": [row for row in index.get("timeline") or [] if overlaps(row)],
            "utterances": [row for row in index.get("utterances") or [] if overlaps(row)],
            "clicks": clicks,
        }

    def call[T](work: Callable[[], T]) -> T:
        tick()
        return work()

    current = await view()
    deps = EditorDeps(
        read_draft=lambda: call(lambda: wait(view)),
        apply=lambda patch: call(lambda: wait(lambda: apply(patch))),
        look=lambda times, sheet: call(lambda: wait(lambda: handoff(lambda: render_look(times, sheet)))),
        speak=lambda text, voice_id: call(
            lambda: wait(
                lambda: handoff(lambda: spoken_duration(workspace_id, video_id, text, voice_id, storage))
            )
        ),
        utterances=lambda: call(
            lambda: [Utterance.model_validate(item) for item in index.get("utterances") or []]
        ),
        focus=lambda event: call(lambda: wait(lambda: focus(event))),
        job_status=lambda job_id: call(lambda: wait(lambda: job(job_id))),
        cancel_job=lambda job_id: call(lambda: wait(lambda: cancel(job_id))),
        index_slice=lambda start, end: _slice(start, end),
    )
    files = ContextFiles(lambda: index_text, lambda: notes["text"], frames, lambda: wait(view).doc)
    settings = get_settings()
    model = chat_model(settings, "agent")
    try:
        vision_model = chat_model(settings, "vision")
    except ProviderError:
        vision_model = model
    stop_flag = threading.Event()
    spent = spent if spent is not None else {}
    spent.setdefault("usd", 0.0)
    spent.setdefault("tokens", 0.0)
    steer_box: list[str] = []
    steer_lock = threading.Lock()
    seen_seq = max((int(event.seq or 0) for event in saved), default=0)

    def take_steers() -> list[str]:
        with steer_lock:
            found = list(steer_box)
            steer_box.clear()
            return found

    agent = build_editor_agent(
        model,
        deps,
        files,
        vision_model=vision_model,
        vision=VisionDeps(
            sample=lambda start, end, fps: [
                f"/context/frames/{name}.jpg" for name in sample(start, end, fps)
            ],
            filmstrip=lambda start, end, count: wait(lambda: filmstrip(start, end, count)),
            save_note=save_note,
        ),
        middleware=[
            TurnGate(
                stop_flag.is_set,
                lambda: spent["usd"] >= settings.agent_turn_max_cost_usd,
                take_steers,
            )
        ],
    )
    messages = _history(saved, current.playback) or [
        {"role": "user", "content": "Make the first draft of this recording."}
    ]
    latest = messages[-1]["content"] if messages else ""
    payload: dict[str, Any] = {"messages": messages}
    if latest.startswith("Make the first draft"):
        payload["pinned_skills"] = ["first-draft"]
    context = TurnContext(
        workspace_id=str(workspace_id),
        video_id=str(video_id),
        chat_id=str(chat_id),
        turn_id=str(turn_id),
        intent=video["intent"],
        cleanup=prefs.cleanup.model_dump(),
        base_rev=current.rev,
    )
    config = {"configurable": {"thread_id": str(turn_id)}, "recursion_limit": 130}

    async def watch() -> None:
        nonlocal seen_seq
        while not stop_flag.is_set():
            async with worker_tx(workspace_id) as conn:
                row = await (
                    await conn.execute("select stop_requested from agent_turns where id = %s", (turn_id,))
                ).fetchone()
                fresh = await list_events(conn, chat_id, seen_seq)
            if row and row["stop_requested"]:
                stop_flag.set()
                return
            for event in fresh:
                seen_seq = max(seen_seq, int(event.seq or 0))
                if event.type == "user" and event.data.steer:
                    text = render_user_turn(
                        event.data.text, list(event.data.mentions), event.data.view, current.playback
                    )
                    with steer_lock:
                        steer_box.append(text)
            await asyncio.sleep(0.4)

    async def saved_event(kind: str, data: Any) -> None:
        async with worker_tx(workspace_id) as conn:
            event = await append_event(
                conn,
                workspace_id=workspace_id,
                chat_id=chat_id,
                video_id=video_id,
                turn_id=turn_id,
                type=kind,
                data=data,
            )
        await events.publish_chat(chat_id, event)

    async def record_call(name: str, tokens: int, cost: float) -> None:
        await _record_model(settings.database_url_worker, workspace_id, video_id, name, tokens, cost)

    async def on_stream(event: dict[str, Any]) -> None:
        await publish_stream_event(
            event,
            chat_id=chat_id,
            turn_id=turn_id,
            spent=spent,
            usd_per_million=settings.agent_usd_per_million_tokens,
            model_name=getattr(model, "model_name", None) or settings.openai_chat_model,
            record=record_call,
            save=saved_event,
            phase=lambda name: _phase(chat_id, turn_id, name),
            final_box=final_box,
        )

    box: queue.Queue[dict[str, Any] | BaseException | None] = queue.Queue()

    def produce() -> None:
        # Sync stream_events v2 raises NotImplementedError. The async stream runs on
        # this thread's own loop so a tool can wait() back onto the worker loop.
        async def drive() -> None:
            try:
                async for event in agent.astream_events(
                    payload, context=context, config=config, version="v2"
                ):
                    box.put(event)
                    if turn_should_stop(stop_flag.is_set(), spent["usd"], settings.agent_turn_max_cost_usd):
                        break
            except Exception as exc:
                if "recursion" in str(exc).lower() or "60 tool" in str(exc):
                    final_box[0] = "Stopped early: this turn hit its tool limit."
                else:
                    box.put(exc)
            box.put(None)

        asyncio.run(drive())

    final_box = [""]
    threading.Thread(target=produce, daemon=True).start()
    watcher = asyncio.create_task(watch())
    try:
        while True:
            item = await asyncio.to_thread(box.get)
            if item is None:
                break
            if isinstance(item, BaseException):
                raise item
            await on_stream(item)
    finally:
        watcher.cancel()
    return final_box[0] or "No changes.", int(spent["tokens"]), round(spent["usd"], 5)


async def _phase(chat_id: UUID, turn_id: UUID, phase: str) -> None:
    await events.publish_chat(
        chat_id,
        PhaseEvent(
            seq=None,
            chat_id=str(chat_id),
            turn_id=str(turn_id),
            at=datetime.now(UTC),
            type="phase",
            data=PhaseData(phase=phase),  # type: ignore[arg-type]
        ),
    )


async def _close(
    workspace_id: UUID,
    video_id: UUID,
    chat_id: UUID,
    turn_id: UUID,
    kind: str,
    status: str,
    text: str | None,
    *,
    code: str | None = None,
    retryable: bool = False,
    duration_ms: int = 0,
    tokens: int = 0,
    cost_usd: float = 0,
) -> None:
    ready = False
    rev = 1
    written = []
    async with worker_tx(workspace_id) as conn:
        if text and code is None:
            written.append(
                await append_event(
                    conn,
                    workspace_id=workspace_id,
                    chat_id=chat_id,
                    video_id=video_id,
                    turn_id=turn_id,
                    type="assistant",
                    data=AssistantData(text=text),
                )
            )
        if code is not None:
            written.append(
                await append_event(
                    conn,
                    workspace_id=workspace_id,
                    chat_id=chat_id,
                    video_id=video_id,
                    turn_id=turn_id,
                    type="error",
                    data=ErrorData(code=code, message=text or "The turn failed.", retryable=retryable),
                )
            )
        if kind == "draft" and status != "failed":
            await save_agent_version(conn, video_id)
            ready = (
                await conn.execute(
                    "update videos set status = 'ready', error = null where id = %s and status = 'drafting'",
                    (video_id,),
                )
            ).rowcount == 1
        elif kind == "draft" and status == "failed":
            await conn.execute(
                "update videos set status = 'failed', error = %s where id = %s and status = 'drafting'",
                ((text or "The editor failed.")[:500], video_id),
            )
            ready = False
        row = await (
            await conn.execute("select rev from edit_drafts where video_id = %s", (video_id,))
        ).fetchone()
        rev = row["rev"] if row else 1
        result = "failed" if status == "failed" else "stopped" if status == "stopped" else "complete"
        written.append(
            await append_event(
                conn,
                workspace_id=workspace_id,
                chat_id=chat_id,
                video_id=video_id,
                turn_id=turn_id,
                type="result",
                data=ResultData(status=result, duration_ms=duration_ms, cost_usd=cost_usd, tokens=tokens),  # type: ignore[arg-type]
            )
        )
        await conn.execute(
            """update agent_turns set status = %s, phase = %s, result_rev = %s, cost_usd = %s,
                      finished_at = now()
               where id = %s and status in ('queued', 'running')""",
            (status, "error" if status == "failed" else status, rev, cost_usd, turn_id),
        )
    for event in written:
        await events.publish_chat(chat_id, event)
    if ready:
        await events.publish(video_id, "draft.changed", DraftChangedData(rev=rev, by="agent"))
        await events.publish(video_id, "video.status", VideoStatusData(status="ready"))
    elif kind == "draft" and status == "failed":
        await events.publish(video_id, "video.status", VideoStatusData(status="failed"))
    await _phase(chat_id, turn_id, "error" if status == "failed" else status)


async def process_turn(workspace_id: UUID, video_id: UUID, turn_id: UUID, storage: GcsStorage) -> None:
    try:
        await _run_turn(workspace_id, video_id, turn_id, storage)
    except OperationalError:
        raise
    except Exception:
        log.exception("Turn %s failed", turn_id)
        await _fail(workspace_id, video_id, turn_id, "internal", "The editor failed unexpectedly.", False)


async def _fail(
    workspace_id: UUID,
    video_id: UUID,
    turn_id: UUID,
    code: str,
    message: str,
    retryable: bool,
    spent: dict[str, float] | None = None,
) -> None:
    async with worker_tx(workspace_id) as conn:
        turn = await (
            await conn.execute("select chat_id, kind, status from agent_turns where id = %s", (turn_id,))
        ).fetchone()
    if turn is None or turn["status"] in ("complete", "stopped", "failed"):
        return
    await _close(
        workspace_id,
        video_id,
        turn["chat_id"],
        turn_id,
        turn["kind"],
        "failed",
        message,
        code=code,
        retryable=retryable,
        tokens=int((spent or {}).get("tokens", 0)),
        cost_usd=round((spent or {}).get("usd", 0.0), 5),
    )


async def _run_turn(workspace_id: UUID, video_id: UUID, turn_id: UUID, storage: GcsStorage) -> None:
    async with worker_tx(workspace_id) as conn:
        turn = await (
            await conn.execute(
                "select * from agent_turns where id = %s and video_id = %s for update",
                (turn_id, video_id),
            )
        ).fetchone()
        if turn is None or turn["status"] in ("complete", "stopped", "failed"):
            return
        chat_id = turn["chat_id"]
        kind = turn["kind"]
        stopped = bool(turn["stop_requested"])
        if not stopped:
            await conn.execute(
                """update agent_turns set status = 'running', phase = 'thinking',
                          started_at = coalesce(started_at, now()) where id = %s""",
                (turn_id,),
            )
    if stopped:
        await _close(
            workspace_id, video_id, chat_id, turn_id, kind, "stopped", "Stopped before the model ran."
        )
        return
    await _phase(chat_id, turn_id, "thinking")
    started = perf_counter()
    spent: dict[str, float] = {"usd": 0.0, "tokens": 0.0}
    try:
        text, tokens, cost = await asyncio.wait_for(
            run_model(workspace_id, video_id, chat_id, turn_id, storage, spent), _TURN_SECONDS
        )
    except TimeoutError:
        await _fail(
            workspace_id, video_id, turn_id, "timed_out", "The turn exceeded 10 minutes.", False, spent
        )
        return
    except ProviderError as exc:
        await _fail(workspace_id, video_id, turn_id, "provider_failed", str(exc), exc.retryable, spent)
        return
    async with worker_tx(workspace_id) as conn:
        row = await (
            await conn.execute("select stop_requested from agent_turns where id = %s", (turn_id,))
        ).fetchone()
    status = "stopped" if row and row["stop_requested"] else "complete"
    await _close(
        workspace_id,
        video_id,
        chat_id,
        turn_id,
        kind,
        status,
        text,
        duration_ms=int((perf_counter() - started) * 1000),
        tokens=tokens,
        cost_usd=cost,
    )
