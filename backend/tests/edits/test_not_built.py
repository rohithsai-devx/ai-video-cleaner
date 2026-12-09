"""Chat routes answer for a real chat; a missing one is a normal not-found."""

import uuid

import httpx
import pytest

# ruff: noqa: F401, F811  (fixtures come from tests.factories and are requested by name)
from tests.factories import _user, api, published, storage

pytestmark = pytest.mark.asyncio(loop_scope="session")

ID = str(uuid.uuid4())
ROUTES: list[tuple[str, str, object]] = [
    ("POST", f"/videos/{ID}/chats", None),
    ("GET", f"/videos/{ID}/chats", None),
    ("POST", f"/chats/{ID}/messages", {"text": "hi"}),
    ("GET", f"/chats/{ID}/events?after=0", None),
    ("GET", f"/chats/{ID}/stream", None),
    ("POST", f"/turns/{ID}/stop", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
async def test_missing_chat_is_not_found(
    api: httpx.AsyncClient, method: str, path: str, body: object
) -> None:
    h = await _user(api)
    r = await api.request(method, path, json=body, headers=h)
    assert r.status_code == 404, r.text
    assert r.json()["code"] == "not_found"


async def test_routes_still_require_auth(api: httpx.AsyncClient) -> None:
    r = await api.get(f"/videos/{ID}/draft")
    assert r.status_code == 401
    assert r.json() == {"code": "unauthorized", "message": "invalid or expired token"}


async def test_invalid_op_body_returns_index(api: httpx.AsyncClient) -> None:
    h = await _user(api)
    r = await api.patch(
        f"/videos/{ID}/draft",
        json={"base_rev": 1, "ops": [{"op": "clip.speed", "clip_id": "c", "speed": 9}]},
        headers=h,
    )
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_op" and r.json()["index"] == 0
    assert "speed" in r.json()["message"]


async def test_chat_view_parses_before_the_501(api: httpx.AsyncClient) -> None:
    h = await _user(api)
    view = {"playhead_out_t": 3.5, "selection": {"kind": "title", "ids": ["t1"]}, "panel": "style"}
    r = await api.post(f"/chats/{ID}/messages", json={"text": "make this shorter", "view": view}, headers=h)
    assert r.status_code == 404, r.text
