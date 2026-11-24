"""POST /runs/{id}/preview: the dry-run plan for an unsaved draft plus its would-be issues.

Runs against the compose Postgres. The preview mirrors what saving the draft would store (same
checks, same issue ids) while writing nothing: no proposal version, no TTS, no voice task.
"""
# ruff: noqa: F401, F811  (fixtures come from test_api)

import copy
from typing import Any
from uuid import UUID

import httpx
from psycopg.types.json import Jsonb

from app.contracts.pipeline import Issue, Script
from app.runs.checks import REVIEWER_CHECK, estimate_script
from app.runs.review import reviewer_issue_id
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


def _draft_body() -> dict[str, Any]:
    """A preview body equal to the stored version 1."""
    return copy.deepcopy({k: FIXTURE[k] for k in ("script", "edit_plan", "seg_contexts")})


async def _preview_run(api: httpx.AsyncClient, storage: FakeStorage) -> tuple[dict[str, str], UUID, str]:
    """(auth header, run id, workspace id) for a run in `awaiting_review` with version 1 stored."""
    h = await _user(api)
    video, run_id = await _run_awaiting_review(api, h, storage)
    return h, UUID(run_id), video["workspace_id"]


async def _run_with_stored_version(
    api: httpx.AsyncClient,
    storage: FakeStorage,
    *,
    script: dict[str, Any],
    checks: list[Any],
) -> tuple[dict[str, str], UUID, str]:
    """A run in `awaiting_review` whose version 1 was stored with the given script and checks."""
    h = await _user(api)
    video = await _uploaded_video(api, h, storage)
    r = await api.post(f"/videos/{video['id']}/runs", json={"mode": "review", "voice": "original"}, headers=h)
    assert r.status_code == 202, r.text
    run_id = UUID(r.json()["run_id"])
    pre = {"duration": 62.0, "keyframes": [], "words": _transcript(FIXTURE["script"]), "segments": []}
    async with worker_tx(video["workspace_id"]) as conn:
        for old, new in [("queued", "preprocessing"), ("preprocessing", "agent_running")]:
            cur = await conn.execute(
                "update runs set status = %s where id = %s and status = %s", (new, run_id, old)
            )
            assert cur.rowcount == 1
        await conn.execute("update runs set pre = %s where id = %s", (Jsonb(pre), run_id))
        await conn.execute(
            "insert into proposals (workspace_id, run_id, version, source, script, edit_plan,"
            " seg_contexts, transcript_ctx, checks) values (%s, %s, 1, 'agent', %s, %s, %s, %s, %s)",
            (
                video["workspace_id"],
                run_id,
                Jsonb(script),
                Jsonb(FIXTURE["edit_plan"]),
                Jsonb(FIXTURE["seg_contexts"]),
                Jsonb(FIXTURE["transcript_ctx"]),
                Jsonb(checks),
            ),
        )
        cur = await conn.execute(
            "update runs set status = %s where id = %s and status = %s",
            ("awaiting_review", run_id, "agent_running"),
        )
        assert cur.rowcount == 1
    return h, run_id, video["workspace_id"]


def _stable_id(where: str) -> str:
    """The id the API gives _reviewer_issue's note on ``where`` (a hash, the same on every version)."""
    return reviewer_issue_id(Issue.model_validate(_reviewer_issue("", where)))


def _reviewer_issue(issue_id: str, where: str) -> dict[str, Any]:
    return {
        "issue_id": issue_id,
        "where": where,
        "span": [0.0, 1.0],
        "problem": "Reviewer note",
        "evidence": "",
        "fix": "",
        "source": "reviewer",
        "check": None,
        "structural": False,
    }


async def test_preview_of_a_clean_draft_plans_the_units_and_finds_no_issues(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id, _ = await _preview_run(api, storage)

    r = await api.post(f"/runs/{run_id}/preview", json=_draft_body(), headers=h)

    assert r.status_code == 200, r.text
    draft = r.json()
    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    assert draft["units"] == view["preview"]["units"]  # the same plan the saved version plays
    assert draft["issues"] == []


async def test_preview_returns_a_failing_drafts_issues_without_writing_a_version(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id, workspace_id = await _preview_run(api, storage)
    body = _draft_body()
    body["script"]["blocks"][0]["text"] = "These words were never spoken here."

    r = await api.post(f"/runs/{run_id}/preview", json=body, headers=h)

    assert r.status_code == 200, r.text
    draft = r.json()
    assert draft["units"]  # the dry-run plan still comes back
    assert "clean_only" in {issue["check"] for issue in draft["issues"]}  # original voice
    async with worker_tx(workspace_id) as conn:
        cur = await conn.execute("select count(*) from proposals where run_id = %s", (run_id,))
        assert await cur.fetchone() == (1,)  # a dry run never writes a proposal version

    # Saving the same draft stores the same cards: a draft card's id matches after a save.
    saved = await api.put(f"/runs/{run_id}/proposal", json={**body, "base_version": 1}, headers=h)
    assert saved.status_code == 200, saved.text
    assert [issue["issue_id"] for issue in draft["issues"]] == [
        issue["issue_id"] for issue in saved.json()["proposal"]["issues"]
    ]


async def test_preview_carries_untouched_reviewer_issues_forward_like_a_save(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    # Version 1 carries advisory reviewer notes on two blocks, with estimates a save would recompute.
    script = estimate_script(Script.model_validate(FIXTURE["script"]))
    checks = [
        *FIXTURE["checks"],
        {
            "name": REVIEWER_CHECK,
            "passed": True,
            "target": "script_writer",
            "message": "",
            "ref_id": None,
            "issues": [_reviewer_issue("rev-b1", "b1"), _reviewer_issue("rev-b2", "b2")],
        },
    ]
    h, run_id, _ = await _run_with_stored_version(
        api, storage, script=script.model_dump(mode="json"), checks=checks
    )

    r = await api.post(f"/runs/{run_id}/preview", json=_draft_body(), headers=h)
    assert [issue["issue_id"] for issue in r.json()["issues"]] == [
        _stable_id("b1"),
        _stable_id("b2"),
    ]  # an untouched draft keeps both notes

    body = _draft_body()
    body["script"]["blocks"][0]["text"] += " Again."
    r = await api.post(f"/runs/{run_id}/preview", json=body, headers=h)
    assert r.status_code == 200, r.text
    reviewer = [issue for issue in r.json()["issues"] if issue["source"] == "reviewer"]
    assert [issue["issue_id"] for issue in reviewer] == [_stable_id("b2")]  # the edited block's note clears

    # A save of the same draft carries forward exactly the same reviewer issues.
    saved = await api.put(f"/runs/{run_id}/proposal", json={**body, "base_version": 1}, headers=h)
    assert saved.status_code == 200, saved.text
    saved_reviewer = [issue for issue in saved.json()["proposal"]["issues"] if issue["source"] == "reviewer"]
    assert [issue["issue_id"] for issue in saved_reviewer] == [_stable_id("b2")]
