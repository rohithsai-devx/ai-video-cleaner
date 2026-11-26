"""Fix with AI and voice preview through the API and worker, against compose Postgres."""
# ruff: noqa: F401, F811  (fixtures come from tests.factories)

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, cast
from uuid import UUID

import httpx
import pytest
from psycopg.types.json import Jsonb

from app.contracts.pipeline import Issue, Proposal, Script
from app.pipeline import stages, worker
from app.pipeline.engines import AgentOutput
from app.pipeline.relay import Task
from app.providers.errors import ProviderError
from app.runs import lifecycle, review, voice_clips
from app.runs.lifecycle import RunRef
from app.runs.timeline import plan_render
from app.shared import db
from app.shared.config import get_settings
from app.shared.storage import GcsStorage
from tests.factories import (
    FIXTURE,
    FakeStorage,
    _run_awaiting_review,
    _transcript,
    _uploaded_video,
    _user,
    api,
    published,
    storage,
    worker_tx,
)
from tests.fixtures.engines import FixtureEngines

INSTRUCTION = "Trim the slow part at the start."


@pytest.fixture
async def worker_pool() -> AsyncIterator[None]:
    url = get_settings().database_url_worker
    assert url, "DATABASE_URL_WORKER must be set for the worker tests"
    await db.open_worker_pool(url)
    try:
        yield
    finally:
        await db.close_worker_pool()


async def _review(
    api: httpx.AsyncClient, storage: FakeStorage, *, voice: str = "original"
) -> tuple[dict[str, str], str, str]:
    """A run awaiting review whose stored pre is a full preprocess result (the fix worker reads it)."""
    h = await _user(api)
    video, run_id = await _run_awaiting_review(api, h, storage)
    pre = {
        "mezz_uri": "gs://b/runs/x/mezz.mp4",
        "audio_uri": "gs://b/runs/x/audio.wav",
        "duration": 62.0,
        "fps": 30.0,
        "width": 1280,
        "height": 720,
        "keyframes": [],
        "segments": [],
        "words": _transcript(FIXTURE["script"]),
    }
    async with worker_tx(video["workspace_id"]) as w:
        await w.execute(
            "update runs set pre = %s, voice = %s, voice_id = %s where id = %s",
            (Jsonb(pre), voice, "coral" if voice == "ai" else None, run_id),
        )
    return h, run_id, video["workspace_id"]


async def _outbox(workspace_id: str, run_id: str) -> list[dict[str, Any]]:
    """Read as the relay role (the only one that may see the outbox)."""
    del workspace_id
    relay_url = get_settings().database_url_relay
    assert relay_url
    conn = await db.connect_as(relay_url, db.RELAY_ROLE)
    try:
        cur = await conn.execute(
            "select queue, task_id, payload from outbox where run_id = %s order by id", (run_id,)
        )
        return list(await cur.fetchall())
    finally:
        await conn.close()


def _fix_task(row: dict[str, Any], run_id: str, workspace_id: str) -> Task:
    return Task(
        task_id=row["task_id"],
        queue=row["queue"],
        run_id=UUID(run_id),
        workspace_id=UUID(workspace_id),
        attempt=int(row["payload"]["attempt"]),
        stage=row["payload"]["stage"],
        payload=row["payload"],
    )


async def test_fix_moves_to_fixing_with_an_outbox_row_and_blocks_edits(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id, ws = await _review(api, storage)
    r = await api.post(f"/runs/{run_id}/fix", json={"base_version": 1, "instruction": INSTRUCTION}, headers=h)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "fixing"

    (row,) = [row for row in await _outbox(ws, run_id) if row["payload"].get("stage") == "fix"]
    assert row["queue"] == "fix"  # U5: its own queue, never behind a full run's agent stage
    nonce = row["payload"]["request"]
    assert row["task_id"] == db.task_id(UUID(run_id), f"fix:v1:{nonce}", 1)
    assert row["payload"]["base_version"] == 1 and row["payload"]["instruction"] == INSTRUCTION

    # While fixing: approve, manual edits and a second fix are refused; the base version still shows.
    assert (await api.post(f"/runs/{run_id}/approve", json={}, headers=h)).status_code == 409
    body = {**{k: FIXTURE[k] for k in ("script", "edit_plan", "seg_contexts")}, "base_version": 1}
    assert (await api.put(f"/runs/{run_id}/proposal", json=body, headers=h)).status_code == 409
    again = await api.post(f"/runs/{run_id}/fix", json={"base_version": 1, "instruction": "x"}, headers=h)
    assert again.status_code == 409
    view = await api.get(f"/runs/{run_id}/proposal", headers=h)
    assert view.status_code == 200 and view.json()["proposal"]["version"] == 1


async def test_fix_refuses_a_stale_base_or_an_empty_request(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id, _ws = await _review(api, storage)
    stale = await api.post(f"/runs/{run_id}/fix", json={"base_version": 7, "instruction": "x"}, headers=h)
    assert stale.status_code == 409
    empty = await api.post(f"/runs/{run_id}/fix", json={"base_version": 1, "issue_ids": ["nope"]}, headers=h)
    assert empty.status_code in (409, 422)
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "awaiting_review"


async def test_fix_worker_saves_version_two_that_passes_checks(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None
) -> None:
    h, run_id, ws = await _review(api, storage)
    assert (
        await api.post(f"/runs/{run_id}/fix", json={"base_version": 1, "instruction": INSTRUCTION}, headers=h)
    ).status_code == 202
    (row,) = [row for row in await _outbox(ws, run_id) if row["payload"].get("stage") == "fix"]
    engines = FixtureEngines(cast(GcsStorage, storage))

    events = await stages.handle(_fix_task(row, run_id, ws), engines, cast(GcsStorage, storage))

    (issues,) = engines.fixed
    assert [(i.source, i.problem) for i in issues] == [("user", INSTRUCTION)]
    assert "run.proposal_ready" in [name for name, _ in events]
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "awaiting_review"
    proposal = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["proposal"]
    assert proposal["version"] == 2 and proposal["source"] == "user"
    assert all(check["passed"] for check in proposal["checks"])


async def _run_row(ws: str, run_id: str) -> dict[str, Any]:
    async with worker_tx(ws) as w:
        cur = await w.execute("select status, flags, last_fix from runs where id = %s", (run_id,))
        row = await cur.fetchone()
    assert row is not None
    return dict(zip(("status", "flags", "last_fix"), row, strict=True))


async def _fix_row(api: httpx.AsyncClient, h: dict[str, str], ws: str, run_id: str) -> dict[str, Any]:
    body = {"base_version": 1, "instruction": INSTRUCTION}
    assert (await api.post(f"/runs/{run_id}/fix", json=body, headers=h)).status_code == 202
    (row,) = [row for row in await _outbox(ws, run_id) if row["payload"].get("stage") == "fix"]
    return row


@pytest.mark.parametrize("failure", ["engine", "terminal_provider", "save_fix"])
async def test_failed_fix_keeps_version_one_and_reports_a_plain_error(
    api: httpx.AsyncClient,
    storage: FakeStorage,
    worker_pool: None,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    """A2-1/A2-4: caught in _fix, a terminal ProviderError, or save_fix raising: never a failed run."""
    h, run_id, ws = await _review(api, storage)
    row = await _fix_row(api, h, ws, run_id)
    engines = FixtureEngines(cast(GcsStorage, storage))
    if failure == "engine":
        engines.fix_error = RuntimeError("model returned garbage")
    elif failure == "terminal_provider":
        engines.fix_error = ProviderError("model returned garbage", retryable=False)
    else:

        async def boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("save returned garbage")

        monkeypatch.setattr(review, "save_fix", boom)

    events = await stages.handle(_fix_task(row, run_id, ws), engines, cast(GcsStorage, storage))

    failed = [payload for name, payload in events if name == "run.fix_failed"]
    assert failed and "garbage" not in failed[0].model_dump_json()
    assert "run.failed" not in [name for name, _ in events]
    run = await _run_row(ws, run_id)
    assert run["status"] == "awaiting_review"
    assert run["last_fix"]["status"] == "failed" and run["last_fix"]["base_version"] == 1
    assert (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["proposal"]["version"] == 1


async def test_a_landed_fix_replaces_flags_and_drops_max_attempts(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None
) -> None:
    """A2-2: no hard check fails on v2, so max_attempts is cleared from runs.flags and the event."""
    h, run_id, ws = await _review(api, storage)
    async with worker_tx(ws) as w:
        await w.execute("update runs set flags = %s where id = %s", (Jsonb(["max_attempts"]), run_id))
    row = await _fix_row(api, h, ws, run_id)
    engines = FixtureEngines(cast(GcsStorage, storage))

    events = await stages.handle(_fix_task(row, run_id, ws), engines, cast(GcsStorage, storage))

    (ready,) = [payload.model_dump() for name, payload in events if name == "run.proposal_ready"]
    assert ready["version"] == 2 and "max_attempts" not in ready["flags"]
    run = await _run_row(ws, run_id)
    assert "max_attempts" not in run["flags"]
    assert run["last_fix"]["status"] == "landed" and run["last_fix"]["version"] == 2


async def test_a_fix_on_a_stale_base_is_dropped_and_recorded(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None
) -> None:
    """A2-5: the base is no longer the latest version, so the fix is set aside."""
    h, run_id, ws = await _review(api, storage)
    row = await _fix_row(api, h, ws, run_id)
    row = {**row, "payload": {**row["payload"], "base_version": 7}}
    engines = FixtureEngines(cast(GcsStorage, storage))

    await stages.handle(_fix_task(row, run_id, ws), engines, cast(GcsStorage, storage))

    assert not engines.fixed
    run = await _run_row(ws, run_id)
    assert run["status"] == "awaiting_review"
    assert run["last_fix"]["status"] == "dropped" and run["last_fix"]["base_version"] == 7


async def test_preview_units_follow_plan_render_and_missing_clips_are_null(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id, _ws = await _review(api, storage, voice="ai")
    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    proposal = Proposal.model_validate(view["proposal"])
    expected = [
        {
            "pieces": [{"src": list(p.src), "speed": p.speed, "freeze_s": p.freeze_s} for p in unit.pieces],
            "audio": unit.audio,
            "block_id": unit.block_id,
            "seconds": unit.seconds,
            "clip_key": unit.audio_key if unit.audio == "clip" else None,
            "audio_offset": unit.audio_offset,
        }
        for unit in plan_render(proposal, voice="ai", fps=30.0, segments=[])
    ]
    preview = view["preview"]
    assert preview["voice"] == "ai"
    assert preview["units"] == expected
    assert preview["clips"] == {block.block_id: None for block in proposal.script.blocks}


async def test_failed_voice_clip_is_listed_and_retry_reenqueues_it(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id, ws = await _review(api, storage, voice="ai")
    proposal = Proposal.model_validate(
        (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["proposal"]
    )
    block = proposal.script.blocks[0]
    gcs = cast(GcsStorage, storage)
    marker = voice_clips.failure_marker(
        voice_clips.clip_uri(gcs, UUID(run_id), voice_clips.resolve_voice("coral"), block.text)
    )
    storage.objects.add(marker)
    storage.blobs[marker] = json.dumps({"failures": 1, "retryable": True}).encode()

    preview = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["preview"]
    assert preview["failed_blocks"] == [block.block_id]
    assert preview["failure_counts"] == {block.block_id: 1}
    assert preview["clips"][block.block_id] is None

    r = await api.post(f"/runs/{run_id}/voice/retry", json={"block_ids": [block.block_id]}, headers=h)
    assert r.status_code == 202, r.text
    again = await api.post(f"/runs/{run_id}/voice/retry", json={"block_ids": [block.block_id]}, headers=h)
    assert again.status_code == 202  # a double click is the same task, not a second one
    voice_rows = [row for row in await _outbox(ws, run_id) if row["payload"].get("stage") == "voice"]
    assert {row["queue"] for row in voice_rows} == {"post-io"}
    assert len(voice_rows) == 1  # one retry task (sha256 task id), the double click deduplicated

    storage.blobs[marker] = json.dumps({"failures": 2, "retryable": True}).encode()
    retried = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["preview"]
    assert retried["failure_counts"] == {block.block_id: 2}

    none = await api.post(f"/runs/{run_id}/voice/retry", json={"block_ids": ["no_such_block"]}, headers=h)
    assert none.status_code == 409


async def test_undo_restores_the_base_version_as_a_new_version(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None
) -> None:
    """Undo after Fix with AI: version n+1 carries version n-1's content, without the hand-edit trust rule."""
    h, run_id, ws = await _review(api, storage)
    assert (
        await api.post(f"/runs/{run_id}/fix", json={"base_version": 1, "instruction": INSTRUCTION}, headers=h)
    ).status_code == 202
    (row,) = [row for row in await _outbox(ws, run_id) if row["payload"].get("stage") == "fix"]
    await stages.handle(
        _fix_task(row, run_id, ws), FixtureEngines(cast(GcsStorage, storage)), cast(GcsStorage, storage)
    )
    v1 = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["proposal"]
    assert v1["version"] == 2

    stale = await api.post(
        f"/runs/{run_id}/proposal/restore", json={"base_version": 1, "version": 1}, headers=h
    )
    assert stale.status_code == 409
    not_earlier = await api.post(
        f"/runs/{run_id}/proposal/restore", json={"base_version": 2, "version": 2}, headers=h
    )
    assert not_earlier.status_code == 409

    r = await api.post(f"/runs/{run_id}/proposal/restore", json={"base_version": 2, "version": 1}, headers=h)
    assert r.status_code == 200, r.text
    restored = r.json()["proposal"]
    assert restored["version"] == 3 and restored["source"] == "user"
    assert Script.model_validate(restored["script"]) == Script.model_validate(FIXTURE["script"])
    assert restored["edit_plan"] == FIXTURE["edit_plan"]


async def test_a_retried_fix_after_a_failure_gets_its_own_task(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None
) -> None:
    """A failed fix leaves the same base version; the retry must not collide with the first task id."""
    h, run_id, ws = await _review(api, storage)
    body = {"base_version": 1, "instruction": INSTRUCTION}
    assert (await api.post(f"/runs/{run_id}/fix", json=body, headers=h)).status_code == 202
    (first,) = [row for row in await _outbox(ws, run_id) if row["payload"].get("stage") == "fix"]
    engines = FixtureEngines(cast(GcsStorage, storage))
    engines.fix_error = RuntimeError("model returned garbage")
    await stages.handle(_fix_task(first, run_id, ws), engines, cast(GcsStorage, storage))
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "awaiting_review"

    assert (await api.post(f"/runs/{run_id}/fix", json=body, headers=h)).status_code == 202
    rows = [row for row in await _outbox(ws, run_id) if row["payload"].get("stage") == "fix"]
    assert len(rows) == 2 and rows[0]["task_id"] != rows[1]["task_id"]


async def test_voice_clips_are_still_made_while_a_fix_runs(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None
) -> None:
    """The preview keeps playing the base version during `fixing`, so its voice task must not be dropped."""
    h, run_id, ws = await _review(api, storage, voice="ai")
    assert (
        await api.post(f"/runs/{run_id}/fix", json={"base_version": 1, "instruction": INSTRUCTION}, headers=h)
    ).status_code == 202
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "fixing"
    task = Task(
        task_id="voice-during-fix",
        queue="post-io",
        run_id=UUID(run_id),
        workspace_id=UUID(ws),
        attempt=1,
        stage="voice",
        payload={"run_id": run_id, "attempt": 1, "stage": "voice", "version": 1},
    )
    engines = FixtureEngines(cast(GcsStorage, storage))

    await stages.handle(task, engines, cast(GcsStorage, storage))

    assert engines.spoken, "the voice task was dropped while the run was fixing"


async def test_the_fix_phase_goes_from_waiting_to_running_then_clears(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None, published: list[Any]
) -> None:
    h, run_id, ws = await _review(api, storage)
    row = await _fix_row(api, h, ws, run_id)
    waiting = (await api.get(f"/runs/{run_id}", headers=h)).json()
    assert (waiting["status"], waiting["stage"], waiting["fix_phase"]) == ("fixing", "fix", "waiting")
    seen: list[str | None] = []

    class _Watch(FixtureEngines):
        async def fix(self, run: RunRef, *args: Any, **kwargs: Any) -> AgentOutput:
            seen.append((await api.get(f"/runs/{run_id}", headers=h)).json()["fix_phase"])
            return await super().fix(run, *args, **kwargs)

    store = cast(GcsStorage, storage)
    await stages.handle(_fix_task(row, run_id, ws), _Watch(store), store)

    assert seen == ["running"]  # committed before the graph runs, so a poll sees it
    statuses = [p.model_dump() for r, name, p in published if r == run_id and name == "run.status"]
    assert {"status": "fixing", "stage": "fix_running"} in statuses
    done = (await api.get(f"/runs/{run_id}", headers=h)).json()
    assert (done["status"], done["fix_phase"]) == ("awaiting_review", None)


async def test_a_landed_fix_names_the_blocks_it_widened_to(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None
) -> None:
    h, run_id, ws = await _review(api, storage)
    row = await _fix_row(api, h, ws, run_id)

    class _Widened(FixtureEngines):
        async def fix(self, *args: Any, **kwargs: Any) -> AgentOutput:
            out = await super().fix(*args, **kwargs)
            return out.model_copy(update={"widened": ["b2"]})

    store = cast(GcsStorage, storage)
    await stages.handle(_fix_task(row, run_id, ws), _Widened(store), store)

    last_fix = (await api.get(f"/runs/{run_id}", headers=h)).json()["last_fix"]
    assert last_fix["status"] == "landed" and last_fix["widened"] == ["b2"]


async def test_a_fix_starts_while_another_runs_agent_stage_holds_the_main_loop(
    api: httpx.AsyncClient, storage: FakeStorage, worker_pool: None
) -> None:
    """U5: the worker drains `fix` in its own loop, so a long agent task does not hold a fix back."""
    # Run B sits in agent_running with an unsent agent task; its propose blocks until released.
    hb = await _user(api)
    video_b = await _uploaded_video(api, hb, storage)
    r = await api.post(
        f"/videos/{video_b['id']}/runs", json={"mode": "review", "voice": "original"}, headers=hb
    )
    assert r.status_code == 202, r.text
    run_b = r.json()["run_id"]
    async with worker_tx(video_b["workspace_id"]) as w:
        pre = {"mezz_uri": "gs://b/m.mp4", "audio_uri": "gs://b/a.wav", "duration": 62.0, "fps": 30.0}
        pre |= {"width": 1280, "height": 720, "keyframes": [], "segments": [], "words": []}
        await w.execute(
            "update runs set status = 'preprocessing', pre = %s where id = %s", (Jsonb(pre), run_b)
        )
    async with worker_tx(video_b["workspace_id"]) as w:
        ref = await lifecycle.load(w, UUID(run_b))
        assert ref is not None
        await lifecycle.advance(w, ref, "agent_running", stage="agent")  # enqueues the agent task
    entered, release, started = asyncio.Event(), asyncio.Event(), asyncio.Event()
    wanted: list[str] = []  # the fix run, known once it exists

    class _Held(FixtureEngines):
        async def propose(self, run: RunRef, *args: Any, **kwargs: Any) -> AgentOutput:
            entered.set()
            await release.wait()
            return await super().propose(run, *args, **kwargs)

        async def fix(
            self, run: RunRef, pre: Any, proposal: Proposal, issues: list[Issue], **kwargs: Any
        ) -> AgentOutput:
            if str(run.id) in wanted:
                started.set()
            return await super().fix(run, pre, proposal, issues, **kwargs)

    assert worker.LOOPS == (worker.QUEUES, worker.FIX_QUEUES) and "fix" not in worker.QUEUES
    stop = asyncio.Event()
    store = cast(GcsStorage, storage)
    loops = (("agent",), worker.FIX_QUEUES)
    drained = asyncio.create_task(worker.drain(stop, _Held(store), store, loops))
    try:
        await asyncio.wait_for(entered.wait(), 15)
        h, run_id, _ws = await _review(api, storage)
        wanted.append(run_id)
        body = {"base_version": 1, "instruction": INSTRUCTION}
        assert (await api.post(f"/runs/{run_id}/fix", json=body, headers=h)).status_code == 202
        await asyncio.wait_for(started.wait(), 15)
        assert not release.is_set()  # the agent task is still held in the other loop
    finally:
        release.set()
        stop.set()
        await asyncio.wait_for(drained, 15)
