"""Build step 2: every editor route exists as a typed contract and answers 501 { code, message }."""

import uuid

import httpx
import pytest

# ruff: noqa: F401, F811  (fixtures come from tests.factories and are requested by name)
from tests.factories import _user, api, published, storage

pytestmark = pytest.mark.asyncio(loop_scope="session")

ID = str(uuid.uuid4())
ROUTES: list[tuple[str, str, object]] = [
    ("PATCH", f"/videos/{ID}", {"title": "New"}),
    ("DELETE", f"/videos/{ID}", None),
    ("GET", f"/videos/{ID}/events", None),
    (
        "POST",
        f"/videos/{ID}/input-events",
        {"source": "extension", "events": [{"t": 1, "kind": "click", "x": 0.5, "y": 0.5}]},
    ),
    ("GET", f"/workspaces/{ID}/preferences", None),
    ("PUT", f"/workspaces/{ID}/preferences", {}),
    ("GET", f"/videos/{ID}/draft", None),
    ("PATCH", f"/videos/{ID}/draft", {"base_rev": 1, "ops": [{"op": "clip.delete", "clip_id": "c1"}]}),
    ("POST", f"/videos/{ID}/draft/undo", {"base_rev": 1}),
    ("POST", f"/videos/{ID}/draft/redo", {"base_rev": 1}),
    ("POST", f"/videos/{ID}/draft/checkout", {"version_id": ID}),
    ("GET", f"/videos/{ID}/versions", None),
    ("POST", f"/videos/{ID}/versions", {"base_rev": 1, "name": "Mine"}),
    ("GET", f"/versions/{ID}", None),
    ("POST", f"/videos/{ID}/chats", None),
    ("GET", f"/videos/{ID}/chats", None),
    ("POST", f"/chats/{ID}/messages", {"text": "hi"}),
    ("GET", f"/chats/{ID}/events?after=0", None),
    ("GET", f"/chats/{ID}/stream", None),
    ("POST", f"/turns/{ID}/stop", None),
    ("POST", f"/videos/{ID}/renders", {"version_id": ID, "preset": "mp4_1080"}),
    ("GET", f"/renders/{ID}", None),
    ("GET", f"/jobs/{ID}", None),
    ("POST", f"/jobs/{ID}/cancel", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
async def test_route_is_a_501_contract(api: httpx.AsyncClient, method: str, path: str, body: object) -> None:
    h = await _user(api)
    r = await api.request(method, path, json=body, headers=h)
    assert r.status_code == 501, r.text
    assert r.json()["code"] == "not_implemented"


async def test_routes_still_require_auth(api: httpx.AsyncClient) -> None:
    r = await api.get(f"/videos/{ID}/draft")
    assert r.status_code == 401
    assert r.json() == {"code": "unauthorized", "message": "invalid or expired token"}


async def test_bodies_are_validated_before_the_501(api: httpx.AsyncClient) -> None:
    h = await _user(api)
    r = await api.patch(
        f"/videos/{ID}/draft",
        json={"base_rev": 1, "ops": [{"op": "clip.speed", "clip_id": "c", "speed": 9}]},
        headers=h,
    )
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_op" and r.json()["index"] == 0
    assert "speed" in r.json()["message"]


async def test_dry_run_and_chat_view_parse_before_the_501(api: httpx.AsyncClient) -> None:
    h = await _user(api)
    ops = [{"op": "clip.rename", "clip_id": "c1", "label": "Intro"}]
    r = await api.patch(f"/videos/{ID}/draft", json={"base_rev": 1, "ops": ops, "dry_run": True}, headers=h)
    assert r.status_code == 501, r.text
    view = {"playhead_out_t": 3.5, "selection": {"kind": "title", "ids": ["t1"]}, "panel": "style"}
    r = await api.post(f"/chats/{ID}/messages", json={"text": "make this shorter", "view": view}, headers=h)
    assert r.status_code == 501, r.text
