"""Review at its interface: versions, the trust rule (one case per rejected field kind), approval.

Runs against the compose Postgres. The trust rule runs through save_edit with the run locked.
"""
# ruff: noqa: F401, F811  (fixtures come from test_api)

import copy
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx
import pytest
from psycopg.types.json import Jsonb

from app.auth.security import decode_token
from app.contracts.events import RunStatusEvent
from app.contracts.pipeline import CheckResult, Issue, Proposal
from app.runs import lifecycle, review
from app.runs.checks import AGENT_ONLY_CHECKS, REVIEWER_CHECK
from app.runs.schemas import ProposalUpdate
from app.shared.db import tenant_tx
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


def _uid(h: dict[str, str]) -> UUID:
    return decode_token(h["Authorization"].removeprefix("Bearer "))


def _body() -> dict[str, Any]:
    """A PUT body equal to the stored version 1."""
    body = copy.deepcopy({k: FIXTURE[k] for k in ("script", "edit_plan", "seg_contexts")})
    return {**body, "base_version": 1}


async def _review_run(
    api: httpx.AsyncClient, storage: FakeStorage, *, fix_options: dict[str, bool] | None = None
) -> tuple[dict[str, str], UUID, UUID]:
    h = await _user(api)
    video, run_id = await _run_awaiting_review(api, h, storage, fix_options=fix_options)
    return h, _uid(h), UUID(run_id)


async def _save(uid: UUID, run_id: UUID, body: dict[str, Any]) -> Proposal:
    async with tenant_tx(uid) as conn:
        run = await lifecycle.load(conn, run_id)
        assert run is not None
        return await review.save_edit(conn, run, ProposalUpdate.model_validate(body))


async def _review_run_with_spot(
    api: httpx.AsyncClient,
    storage: FakeStorage,
    *,
    with_peaks: bool = False,
    edit_plan: dict[str, Any] | None = None,
    spot: dict[str, Any] | None = None,
) -> tuple[dict[str, str], UUID, UUID]:
    h = await _user(api)
    uid = _uid(h)
    video = await _uploaded_video(api, h, storage)
    async with tenant_tx(uid) as conn:
        run, _ = await lifecycle.start(
            conn, video_id=UUID(video["id"]), mode="review", voice="original", voice_id=None
        )
    pre = {
        "duration": 62.0,
        "keyframes": [],
        "words": _transcript(FIXTURE["script"]),
        "segments": [],
    }
    if with_peaks:
        peaks_uri = f"gs://test-bucket/runs/{run.id}/pre/audio-peaks.json"
        pre["peaks_uri"] = peaks_uri
        storage.objects.add(peaks_uri)
    block_id = FIXTURE["script"]["blocks"][0]["block_id"]
    if spot is None:
        spot = {
            "spot_id": "spot_01",
            "span": [0.0, 2.0],
            "question": "Should this line stay in the video?",
            "fixes": [
                {
                    "fix_id": "fix_01",
                    "label": "Use a shorter line",
                    "patch": {
                        "block": {
                            "block_id": block_id,
                            "text": "Today I'll show how to export the quarterly report.",
                        }
                    },
                }
            ],
            "chosen_fix_id": None,
            "chosen_by": None,
        }
    async with worker_tx(video["workspace_id"]) as conn:
        current = await lifecycle.load(conn, run.id)
        assert current is not None
        await lifecycle.advance(conn, current, "preprocessing", stage="preprocess")
        current = await lifecycle.load(conn, run.id)
        assert current is not None
        await lifecycle.advance(conn, current, "agent_running", stage="agent")
        await conn.execute("update runs set pre = %s where id = %s", (Jsonb(pre), run.id))
        await conn.execute(
            "insert into proposals (workspace_id, run_id, version, source, script, edit_plan,"
            " seg_contexts, transcript_ctx, checks, spots)"
            " values (%s, %s, 1, 'agent', %s, %s, %s, %s, %s, %s)",
            (
                video["workspace_id"],
                run.id,
                Jsonb(FIXTURE["script"]),
                Jsonb(edit_plan if edit_plan is not None else FIXTURE["edit_plan"]),
                Jsonb(FIXTURE["seg_contexts"]),
                Jsonb(FIXTURE["transcript_ctx"]),
                Jsonb(FIXTURE["checks"]),
                Jsonb([spot]),
            ),
        )
        current = await lifecycle.load(conn, run.id)
        assert current is not None
        await lifecycle.advance(conn, current, "awaiting_review", stage="review")
    return h, uid, run.id


def _block(b: dict[str, Any]) -> None:
    b["script"]["blocks"].pop(0)


def _block_timing(b: dict[str, Any]) -> None:
    b["script"]["blocks"][0]["target_max"] += 1


def _entry_removed(b: dict[str, Any]) -> None:
    b["edit_plan"]["entries"].pop(0)


def _entry_src(b: dict[str, Any]) -> None:
    src = b["edit_plan"]["entries"][0]["src"]
    b["edit_plan"]["entries"][0]["src"] = [src[0], src[1] + 0.5]


def _entry_freeze(b: dict[str, Any]) -> None:
    b["edit_plan"]["entries"][0]["freeze_s"] = 1.0


def _entry_block_id(b: dict[str, Any]) -> None:
    b["edit_plan"]["entries"][0]["block_id"] = "b-hijacked"


def _context_label(b: dict[str, Any]) -> None:
    b["seg_contexts"][0]["label"] += " (edited)"


def _context_removed(b: dict[str, Any]) -> None:
    b["seg_contexts"].pop(0)


# one case per rejected field kind: (id, mutation, the field path the error must name)
REJECTED: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    ("script-block-removed", _block, "script.blocks ids"),
    ("script-block-timing", _block_timing, "target_max"),
    ("edit-entry-removed", _entry_removed, "edit_plan.entries ids"),
    ("edit-entry-src", _entry_src, ".src"),
    ("edit-entry-freeze", _entry_freeze, ".freeze_s"),
    ("edit-entry-block-id", _entry_block_id, ".block_id"),
    ("seg-context-label", _context_label, ".label"),
    ("seg-context-removed", _context_removed, "seg_contexts ids"),
]


@pytest.mark.parametrize(
    ("mutate", "field"), [(m, f) for _, m, f in REJECTED], ids=[i for i, _, _ in REJECTED]
)
async def test_trust_rule_refuses_a_non_editable_field(
    api: httpx.AsyncClient, storage: FakeStorage, mutate: Callable[[dict[str, Any]], None], field: str
) -> None:
    h, uid, run_id = await _review_run(api, storage)
    body = _body()
    mutate(body)
    with pytest.raises(review.EditNotAllowed, match=re.escape(field)):
        await _save(uid, run_id, body)
    assert (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["proposal"]["version"] == 1


async def test_editable_fields_save_as_version_two(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h, uid, run_id = await _review_run(api, storage)
    body = _body()
    body["script"]["blocks"][0]["text"] = "Edited opening line."
    body["script"]["blocks"][0]["est_dur"] = 999
    body["edit_plan"]["entries"][0].update(action="speed", speed=1.5)
    body["seg_contexts"][0]["must_keep"] = [[0.0, 1.0]]

    saved = await _save(uid, run_id, body)
    assert saved.script.blocks[0].est_dur == 1.5
    assert saved.version == 2 and saved.source == "user"
    proposal_view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    assert proposal_view["script_lines"] == []
    assert proposal_view["waveform_url"] is None
    view = proposal_view["proposal"]
    assert view["version"] == 2 and view["script"]["blocks"][0]["text"] == "Edited opening line."


async def test_user_edit_can_override_a_disabled_fix_option(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, uid, run_id = await _review_run(
        api,
        storage,
        fix_options={"pauses": True, "filler": True, "retakes": True, "slow_parts": False},
    )
    body = _body()
    body["edit_plan"]["entries"][0].update(action="speed", speed=1.5)

    saved = await _save(uid, run_id, body)
    result = next(check for check in saved.checks if check.name == "fix_options_respected")
    assert saved.source == "user" and result.passed is True


async def test_queued_run_is_not_reviewable(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    video = await _uploaded_video(api, h, storage)
    async with tenant_tx(_uid(h)) as conn:
        ref, _ = await lifecycle.start(
            conn, video_id=UUID(video["id"]), mode="review", voice="original", voice_id=None
        )
    with pytest.raises(review.NotReviewable):
        await _save(_uid(h), ref.id, _body())
    async with tenant_tx(_uid(h)) as conn:
        run = await lifecycle.load(conn, ref.id)
        assert run is not None
        with pytest.raises(review.NotReviewable):
            await review.approve(conn, run)


async def test_awaiting_review_without_a_proposal_has_no_proposal(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h = await _user(api)
    video = await _uploaded_video(api, h, storage)
    async with tenant_tx(_uid(h)) as conn:
        ref, _ = await lifecycle.start(
            conn, video_id=UUID(video["id"]), mode="review", voice="original", voice_id=None
        )
    async with worker_tx(video["workspace_id"]) as w:
        for to in ("preprocessing", "agent_running", "awaiting_review"):
            run = await lifecycle.load(w, ref.id)
            assert run is not None
            await lifecycle.advance(w, run, to)  # type: ignore[arg-type]
    with pytest.raises(review.NoProposal):
        await _save(_uid(h), ref.id, _body())


async def test_approve_refuses_an_edl_that_breaks_the_render(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, uid, run_id = await _review_run(api, storage)
    body = _body()
    body["edit_plan"]["entries"][0].update(action="speed", speed=5.0)
    await _save(uid, run_id, body)  # saved, with a failed check

    async with tenant_tx(uid) as conn:
        run = await lifecycle.load(conn, run_id)
        assert run is not None
        with pytest.raises(review.InvalidEdl) as e:
            await review.approve(conn, run)
    assert e.value.check.name == "edl_valid" and not e.value.check.passed
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "awaiting_review"


async def test_approve_marks_video_rendering_and_emits_status(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, uid, run_id = await _review_run(api, storage)
    video_id = (await api.get(f"/runs/{run_id}", headers=h)).json()["video_id"]
    async with tenant_tx(uid) as conn:
        run = await lifecycle.load(conn, run_id)
        assert run is not None
        events = await review.approve(conn, run)
    assert events == [("run.status", RunStatusEvent(status="approved", stage="approved"))]
    assert (await api.get(f"/videos/{video_id}", headers=h)).json()["status"] == "rendering"
    body = (await api.get(f"/runs/{run_id}", headers=h)).json()
    assert body["status"] == "approved" and body["stage"] == "approved"


async def test_agent_copy_with_an_id_does_not_block_approve(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    # The user cannot edit reasoning, so a reasons_plain failure must not strand the run in review.
    plan = copy.deepcopy(FIXTURE["edit_plan"])
    cut = next(entry for entry in plan["entries"] if entry["action"] == "cut")
    cut["reasoning"] = f"Cut {cut['seg_id']} as idle"
    h = await _user(api)
    _video, run = await _run_awaiting_review(api, h, storage, edit_plan=plan)
    uid, run_id = _uid(h), UUID(run)

    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    assert all(not re.search(r"seg_\w+", change["reason"]) for change in view["changes"])
    assert all(check["name"] != "reasons_plain" for check in view["proposal"]["checks"])

    async with tenant_tx(uid) as conn:
        run_ref = await lifecycle.load(conn, run_id)
        assert run_ref is not None
        await review.approve(conn, run_ref)
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "approved"


async def test_chosen_fix_is_saved_and_returned_in_proposal_view(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, uid, run_id = await _review_run_with_spot(api, storage)
    body = _body()
    body["chosen_fixes"] = {"spot_01": "fix_01"}
    run = (await api.get(f"/runs/{run_id}", headers=h)).json()
    items = (await api.get(f"/videos/{run['video_id']}/runs", headers=h)).json()
    assert items[0]["needs_you"] == 1

    response = await api.put(f"/runs/{run_id}/proposal", json=body, headers=h)

    assert response.status_code == 200, response.text
    spot = response.json()["spots"][0]
    assert spot["chosen_fix_id"] == "fix_01" and spot["chosen_by"] == "user"
    run = (await api.get(f"/runs/{run_id}", headers=h)).json()
    items = (await api.get(f"/videos/{run['video_id']}/runs", headers=h)).json()
    assert items[0]["needs_you"] == 0
    async with tenant_tx(uid) as conn:
        cur = await conn.execute(
            "select e.kind, e.target_id, e.user_value from review_edits e"
            " join proposals p on p.id = e.proposal_id where p.run_id = %s and e.kind = 'fix_chosen'",
            (run_id,),
        )
        saved_choice = await cur.fetchone()
    assert saved_choice is not None
    assert saved_choice["target_id"] == "spot_01"
    assert saved_choice["user_value"] == {"fix_id": "fix_01", "by": "user"}


async def test_approve_applies_the_default_fix_to_a_new_version(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, _, run_id = await _review_run_with_spot(api, storage)

    response = await api.post(f"/runs/{run_id}/approve", json={"base_version": 1}, headers=h)

    assert response.status_code == 202, response.text
    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    assert view["proposal"]["version"] == 2
    assert view["proposal"]["source"] == "user"
    assert (
        view["proposal"]["script"]["blocks"][0]["text"]
        == "Today I'll show how to export the quarterly report."
    )
    assert view["spots"][0]["chosen_fix_id"] == "fix_01"
    assert view["spots"][0]["chosen_by"] == "default"


async def test_approve_leaves_an_open_spot_whose_fix_no_longer_fits(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    """A spot saved before fixes were validated must not block the render the user is looking at.

    Its default fix says words the recording never contains, so approve approves the stored draft
    unchanged, leaves the spot open and records no default choice.
    """
    spot = {
        "spot_id": "spot_01",
        "span": [0.0, 4.0],
        "question": "Should the opening mention the warning?",
        "fixes": [
            {
                "fix_id": "fix_01",
                "label": "Say something new",
                "patch": {"block": {"block_id": "b1", "text": "zzqx zzqx zzqx"}},
            }
        ],
        "chosen_fix_id": None,
        "chosen_by": None,
    }
    h, _, run_id = await _review_run_with_spot(api, storage, spot=spot)

    response = await api.post(f"/runs/{run_id}/approve", json={"base_version": 1}, headers=h)

    assert response.status_code == 202, response.text
    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    assert view["spots"][0]["chosen_fix_id"] is None  # left open, not defaulted
    assert view["proposal"]["script"]["blocks"][0]["text"] == FIXTURE["script"]["blocks"][0]["text"]
    async with tenant_tx(_uid(h)) as cur:
        cur = await cur.execute(
            "select 1 from review_edits e join proposals p on p.id = e.proposal_id"
            " where p.run_id = %s and e.kind = 'fix_chosen'",
            (run_id,),
        )
        assert await cur.fetchone() is None


async def test_approve_default_entry_fix_keeps_a_split_scenes_entries(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    """A default entry patch names a seg_id and hits every entry with it, in place.

    A scene split into several cut entries must keep all of them, in order, when approve applies
    a spot's default fix; the patched action/speed land on each of them.
    """
    plan = copy.deepcopy(FIXTURE["edit_plan"])
    seg03 = next(entry for entry in plan["entries"] if entry["seg_id"] == "seg_03")
    split = [dict(seg03, src=[18.0, 30.0]), dict(seg03, src=[30.0, 41.5])]
    plan["entries"][2:3] = split
    spot = {
        "spot_id": "spot_01",
        "span": [18.0, 20.0],
        "question": "Is this part too slow?",
        "fixes": [
            {
                "fix_id": "fix_01",
                "label": "Play it faster",
                "patch": {"entry": {"seg_id": "seg_03", "action": "speed", "speed": 1.5}},
            }
        ],
        "chosen_fix_id": None,
        "chosen_by": None,
    }
    h, _, run_id = await _review_run_with_spot(api, storage, edit_plan=plan, spot=spot)

    response = await api.post(f"/runs/{run_id}/approve", json={"base_version": 1}, headers=h)

    assert response.status_code == 202, response.text
    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    entries = view["proposal"]["edit_plan"]["entries"]
    assert [entry["seg_id"] for entry in entries] == [
        "seg_01",
        "seg_02",
        "seg_03",
        "seg_03",
        "seg_04",
        "seg_05",
        "seg_06",
    ]  # count and order survive the patch
    assert [entry["src"] for entry in entries[2:4]] == [[18.0, 30.0], [30.0, 41.5]]  # positions kept
    assert [(entry["action"], entry["speed"]) for entry in entries[2:4]] == [("speed", 1.5), ("speed", 1.5)]
    assert (entries[0]["action"], entries[1]["action"], entries[4]["action"]) == (
        "keep",
        "cut",
        "cut",
    )  # untouched entries keep their action


async def test_proposal_view_signs_preprocess_waveform_peaks(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, _, run_id = await _review_run_with_spot(api, storage, with_peaks=True)

    response = await api.get(f"/runs/{run_id}/proposal", headers=h)

    assert response.status_code == 200, response.text
    assert response.json()["waveform_url"] == (f"http://fake-play/runs/{run_id}/pre/audio-peaks.json")


async def test_save_on_a_stale_base_version_is_a_version_conflict(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, uid, run_id = await _review_run(api, storage)
    await _save(uid, run_id, _body())  # someone else saved version 2
    body = _body()
    body["script"]["blocks"][0]["text"] = "My edit on version 1."
    with pytest.raises(review.VersionConflict):
        await _save(uid, run_id, body)

    r = await api.put(f"/runs/{run_id}/proposal", json=body, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "version_conflict", r.text
    assert (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["proposal"]["version"] == 2

    r = await api.put(f"/runs/{run_id}/proposal", json={**body, "base_version": 2}, headers=h)
    assert r.status_code == 200 and r.json()["proposal"]["version"] == 3, r.text


async def test_put_requires_base_version(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h, _, run_id = await _review_run(api, storage)
    body = _body()
    del body["base_version"]
    assert (await api.put(f"/runs/{run_id}/proposal", json=body, headers=h)).status_code == 422


async def test_approve_on_a_stale_base_version_is_a_version_conflict(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, uid, run_id = await _review_run(api, storage)
    await _save(uid, run_id, _body())  # version 2
    r = await api.post(f"/runs/{run_id}/approve", json={"base_version": 1}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "version_conflict", r.text
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "awaiting_review"

    r = await api.post(f"/runs/{run_id}/approve", json={"base_version": 2}, headers=h)
    assert r.status_code == 202, r.text


async def test_approve_without_a_body_approves_the_latest(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, _, run_id = await _review_run(api, storage)
    r = await api.post(f"/runs/{run_id}/approve", headers=h)
    assert r.status_code == 202, r.text


# ---------- issues_of: one review card per issue_id ----------


def _card(issue_id: str, *, structural: bool = False, problem: str = "problem") -> Issue:
    return Issue(
        issue_id=issue_id,
        where="b1",
        span=(0.0, 1.0),
        problem=problem,
        source="check",
        check="length_fit",
        structural=structural,
    )


def _result(name: str, issues: list[Issue], *, passed: bool | None = None) -> CheckResult:
    return CheckResult(
        name=name,
        passed=not issues if passed is None else passed,
        target="script_writer",
        issues=issues,
    )


def test_issues_of_returns_one_card_per_issue_id() -> None:
    first = _card("dup", problem="first copy")
    repeated = _card("dup", structural=True, problem="saved again in a later version")
    alone = _card("only-here")
    checks = [
        _result("length_fit", [first, alone]),
        _result("edl_valid", [repeated]),  # the same check issue saved again by a later version
    ]

    issues = review.issues_of(checks)

    assert [issue.issue_id for issue in issues] == ["dup", "only-here"]  # first occurrence wins
    assert issues[0].problem == "first copy"
    assert issues[0].structural is True  # any structural copy upgrades the kept card


def test_issues_of_never_downgrades_a_structural_card() -> None:
    structural = _card("dup", structural=True, problem="first copy")
    plain = _card("dup", problem="saved again in a later version")

    issues = review.issues_of([_result("length_fit", [structural]), _result("edl_valid", [plain])])

    assert [issue.issue_id for issue in issues] == ["dup"]
    assert issues[0].structural is True and issues[0].problem == "first copy"


def test_issues_of_skips_agent_only_and_passing_checks() -> None:
    agent_only = next(iter(AGENT_ONLY_CHECKS))
    checks = [
        _result("edl_valid", []),  # passing: its (empty) issues never show
        _result(agent_only, [_card("agent-only")]),  # the user cannot fix these
        _result(REVIEWER_CHECK, [_card("reviewer")], passed=True),  # advisory reviewer issues are kept
        _result("length_fit", [_card("open")]),
    ]

    issues = review.issues_of(checks)

    # A reviewer note's id is re-keyed to its content hash, so it is stable across versions.
    assert [issue.issue_id for issue in issues] == [review.reviewer_issue_id(_card("reviewer")), "open"]


async def test_review_on_a_run_not_awaiting_review_is_not_awaiting_review(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, _, run_id = await _review_run(api, storage)
    r = await api.post(f"/runs/{run_id}/approve", json={"base_version": 1}, headers=h)
    assert r.status_code == 202, r.text
    r = await api.put(f"/runs/{run_id}/proposal", json=_body(), headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_awaiting_review", r.text
    r = await api.post(f"/runs/{run_id}/approve", json={"base_version": 1}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_awaiting_review", r.text


async def test_a_missing_key_term_is_soft_and_does_not_block_approve(
    api: httpx.AsyncClient, storage: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    # C4: a dropped key term is advice for the viewer, not a gate. The API fixture has no scene
    # packet for key_terms_kept to read, so the recheck reports the failure directly.
    missing = CheckResult(
        name="key_terms_kept",
        passed=False,
        target="script_writer",
        message="b2 drops PDF",
        ref_id="b2",
        issues=[
            Issue(
                issue_id="k1",
                where="b2",
                span=(18.0, 41.5),
                problem="The narration drops PDF, which the speaker said or the screen shows here.",
                source="check",
                check="key_terms_kept",
            )
        ],
    )
    recheck = review.recheck
    monkeypatch.setattr(review, "recheck", lambda *a, **k: [*recheck(*a, **k), missing])
    h, uid, run_id = await _review_run(api, storage)

    (issue,) = [issue for issue in review.issues_of([missing]) if issue.check == "key_terms_kept"]
    assert issue.blocking is False
    async with tenant_tx(uid) as conn:
        run = await lifecycle.load(conn, run_id)
        assert run is not None
        await review.approve(conn, run)
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "approved"


async def test_an_old_proposal_with_a_failed_length_fit_loads_and_approves(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    # C5: rows saved before the check was removed (no ``blocking`` key) still validate, and only a
    # fresh recheck gates approve.
    h = await _user(api)
    video, run = await _run_awaiting_review(api, h, storage)
    uid, run_id = _uid(h), UUID(run)
    length_fit = {
        "name": "length_fit",
        "passed": False,
        "target": "script_writer",
        "message": "b2: 5 s of narration for 7–9.8 s of picture",
        "ref_id": "b2",
        "issues": [
            {
                "issue_id": "i1",
                "where": "b2",
                "span": [18.0, 41.5],
                "problem": "5 s of narration for 7–9.8 s of picture",
                "source": "check",
                "check": "length_fit",
            }
        ],
    }
    async with worker_tx(video["workspace_id"]) as w:
        await w.execute(
            "insert into proposals (workspace_id, run_id, version, source, script, edit_plan,"
            " seg_contexts, transcript_ctx, checks) values (%s, %s, 2, 'user', %s, %s, %s, %s, %s)",
            (
                video["workspace_id"],
                run_id,
                Jsonb(FIXTURE["script"]),
                Jsonb(FIXTURE["edit_plan"]),
                Jsonb(FIXTURE["seg_contexts"]),
                Jsonb(FIXTURE["transcript_ctx"]),
                Jsonb([*FIXTURE["checks"], length_fit]),
            ),
        )

    view = await api.get(f"/runs/{run_id}/proposal", headers=h)
    assert view.status_code == 200, view.text
    async with tenant_tx(uid) as conn:
        run_ref = await lifecycle.load(conn, run_id)
        assert run_ref is not None
        await review.approve(conn, run_ref)
    assert (await api.get(f"/runs/{run_id}", headers=h)).json()["status"] == "approved"


async def test_restore_writes_the_old_versions_spots_and_answers(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    """A1-2 and A1-8: Undo brings back the restored version's spots, answered as they were then."""
    h, uid, run_id = await _review_run_with_spot(api, storage)
    assert (await api.put(f"/runs/{run_id}/proposal", json=_body(), headers=h)).status_code == 200  # v2
    answer = {**_body(), "base_version": 2, "chosen_fixes": {"spot_01": "fix_01"}}
    v3 = await api.put(f"/runs/{run_id}/proposal", json=answer, headers=h)
    assert v3.status_code == 200, v3.text
    assert v3.json()["spots"][0]["chosen_fix_id"] == "fix_01"
    async with tenant_tx(uid) as conn:
        cur = await conn.execute("select workspace_id from runs where id = %s", (run_id,))
        row = await cur.fetchone()
    assert row is not None
    # v4 loses the spot (as a fix that reworded its block would), so restoring v2 must not copy v4's
    async with worker_tx(str(row["workspace_id"])) as w:
        await w.execute(
            "insert into proposals (workspace_id, run_id, version, source, origin, script, edit_plan,"
            " seg_contexts, transcript_ctx, checks, spots) select workspace_id, run_id, 4, 'user', 'fix',"
            " script, edit_plan, seg_contexts, transcript_ctx, checks, '[]'::jsonb from proposals"
            " where run_id = %s and version = 3",
            (run_id,),
        )

    r = await api.post(f"/runs/{run_id}/proposal/restore", json={"base_version": 4, "version": 2}, headers=h)

    assert r.status_code == 200, r.text
    view = r.json()
    assert view["proposal"]["version"] == 5 and view["proposal"]["origin"] == "restore"
    assert [spot["spot_id"] for spot in view["spots"]] == ["spot_01"]
    assert view["spots"][0]["chosen_fix_id"] is None  # unanswered at v2, though answered on v3
    assert view["needs_you_summary"]["questions"] == 1
    again = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    assert again["spots"][0]["chosen_fix_id"] is None


def _spot_with_keep(agent_text: str) -> dict[str, Any]:
    """A question whose agent fix rewrites block 1, plus the "Keep as is" code added."""
    block_id = FIXTURE["script"]["blocks"][0]["block_id"]
    return {
        "spot_id": "spot_01",
        "span": [0.0, 4.0],
        "question": "Should this line stay as it is?",
        "fixes": [
            {
                "fix_id": "fix_01",
                "label": "Use a shorter line",
                "patch": {"block": {"block_id": block_id, "text": agent_text}},
            },
            {"fix_id": "keep_01", "label": "Keep as is", "patch": {}, "by": "code"},
        ],
        "chosen_fix_id": None,
        "chosen_by": None,
    }


async def test_choosing_keep_as_is_saves_a_version_identical_to_the_base(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    spot = _spot_with_keep("Today I'll show how to export the quarterly report.")
    h, _, run_id = await _review_run_with_spot(api, storage, spot=spot)
    base = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["proposal"]
    body = {**_body(), "chosen_fixes": {"spot_01": "keep_01"}}

    response = await api.put(f"/runs/{run_id}/proposal", json=body, headers=h)

    assert response.status_code == 200, response.text
    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    saved = view["proposal"]
    assert saved["version"] == 2
    assert [b["text"] for b in saved["script"]["blocks"]] == [b["text"] for b in base["script"]["blocks"]]
    assert saved["edit_plan"] == base["edit_plan"]
    assert view["spots"][0]["chosen_fix_id"] == "keep_01" and view["spots"][0]["chosen_by"] == "user"

    approved = await api.post(f"/runs/{run_id}/approve", json={"base_version": 2}, headers=h)
    assert approved.status_code == 202, approved.text
    final = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()["proposal"]
    assert final["script"]["blocks"][0]["text"] == base["script"]["blocks"][0]["text"]


async def test_approve_never_picks_a_code_added_keep_as_the_default(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    # The agent's only fix says words the recording never contains, so it cannot be the default; the
    # "Keep as is" code added is not the agent's choice either, so the question stays open.
    h, _, run_id = await _review_run_with_spot(api, storage, spot=_spot_with_keep("zzqx zzqx zzqx"))
    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    assert view["spots"][0]["default_fix_id"] is None

    response = await api.post(f"/runs/{run_id}/approve", json={"base_version": 1}, headers=h)

    assert response.status_code == 202, response.text
    view = (await api.get(f"/runs/{run_id}/proposal", headers=h)).json()
    assert view["spots"][0]["chosen_fix_id"] is None
