"""Hand edits keep line moments (spec B5): the server re-splits a block's text into its lines.

Runs against the compose Postgres, like test_review.
"""
# ruff: noqa: F401, F811  (fixtures come from test_api)

import copy
from typing import Any
from uuid import UUID

import httpx
from psycopg.types.json import Jsonb

from app.contracts.pipeline import Script
from app.runs.schemas import PreviewRequest, ProposalUpdate
from tests.factories import (
    FIXTURE,
    FakeStorage,
    _run_awaiting_review,
    _user,
    api,
    published,
    storage,
    worker_tx,
)

LINES = [
    {"text": "Open the Reports tab and choose Export from the toolbar.", "event_t": 18.0},
    {
        "text": "Pick the PDF format, which keeps the table layout, then confirm the date range.",
        "event_t": 30.0,
    },
]


def _with_lines() -> dict[str, Any]:
    script = copy.deepcopy(FIXTURE["script"])
    script["blocks"][1]["lines"] = LINES
    assert script["blocks"][1]["text"] == " ".join(line["text"] for line in LINES)
    return script


async def _run_with_lines(api: httpx.AsyncClient, storage: FakeStorage) -> tuple[dict[str, str], str]:
    h = await _user(api)
    video, run_id = await _run_awaiting_review(api, h, storage)
    async with worker_tx(video["workspace_id"]) as conn:  # proposals are append-only: a v2 with lines
        await conn.execute(
            "insert into proposals (workspace_id, run_id, version, source, script, edit_plan,"
            " seg_contexts, transcript_ctx, checks) values (%s, %s, 2, 'user', %s, %s, %s, %s, %s)",
            (
                video["workspace_id"],
                run_id,
                Jsonb(_with_lines()),
                Jsonb(FIXTURE["edit_plan"]),
                Jsonb(FIXTURE["seg_contexts"]),
                Jsonb(FIXTURE["transcript_ctx"]),
                Jsonb(FIXTURE["checks"]),
            ),
        )
    return h, run_id


def _edited(text: str) -> dict[str, Any]:
    """The PUT body the script panel sends: the block's new text, its old lines left as they were."""
    script = _with_lines()
    script["blocks"][1]["text"] = text
    edit = {k: copy.deepcopy(FIXTURE[k]) for k in ("edit_plan", "seg_contexts")}
    return {"script": script, **edit, "base_version": 2}


async def test_a_hand_edit_keeps_each_lines_moment_by_position(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id = await _run_with_lines(api, storage)
    body = _edited(
        "Open the Reports tab and pick Export. Choose PDF to keep the table layout. Then confirm the dates."
    )
    response = await api.put(f"/runs/{run_id}/proposal", json=body, headers=h)
    assert response.status_code == 200, response.text
    block = response.json()["proposal"]["script"]["blocks"][1]
    # sentence 1 keeps line 1's moment, sentence 2 line 2's, the added sentence follows line 2
    assert block["lines"] == [
        {"text": "Open the Reports tab and pick Export.", "event_t": 18.0},
        {"text": "Choose PDF to keep the table layout. Then confirm the dates.", "event_t": 30.0},
    ]
    assert block["text"] == " ".join(line["text"] for line in block["lines"])


async def test_a_removed_sentence_frees_its_moment_and_client_moments_are_ignored(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id = await _run_with_lines(api, storage)
    body = _edited("Open the Reports tab and choose Export.")
    body["script"]["blocks"][1]["lines"] = [
        {"text": "Open the Reports tab and choose Export.", "event_t": 40.0}
    ]
    response = await api.put(f"/runs/{run_id}/proposal", json=body, headers=h)
    assert response.status_code == 200, response.text
    assert response.json()["proposal"]["script"]["blocks"][1]["lines"] == [
        {"text": "Open the Reports tab and choose Export.", "event_t": 18.0}
    ]


async def test_the_draft_preview_plans_the_re_split_lines(
    api: httpx.AsyncClient, storage: FakeStorage
) -> None:
    h, run_id = await _run_with_lines(api, storage)
    body = _edited("Open the Reports tab. Pick PDF.")
    body.pop("base_version")
    response = await api.post(f"/runs/{run_id}/preview", json=body, headers=h)
    assert response.status_code == 200, response.text


def test_stale_client_lines_are_dropped_before_validation() -> None:
    body = _edited("Something new.")
    update = ProposalUpdate.model_validate(body)
    assert update.script.blocks[1].lines == [] and update.script.blocks[1].text == "Something new."
    same = ProposalUpdate.model_validate({**body, "script": _with_lines()})
    assert [line.event_t for line in same.script.blocks[1].lines] == [18.0, 30.0]
    draft = PreviewRequest.model_validate({k: v for k, v in body.items() if k != "base_version"})
    assert draft.script.blocks[1].lines == []
    assert Script.model_validate(_with_lines()).blocks[1].lines[0].event_t == 18.0
