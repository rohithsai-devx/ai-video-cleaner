"""Every error body is `{ code, message }` with a typed code, whoever raised it (design §10)."""

import httpx
import pytest

# ruff: noqa: F401, F811  (fixtures come from tests.factories and are requested by name)
from tests.factories import _user, api, published, storage

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_unknown_route_is_not_found(api: httpx.AsyncClient) -> None:
    r = await api.get("/no-such-route")
    assert r.status_code == 404
    assert r.json() == {"code": "not_found", "message": "Not Found"}


async def test_validation_failure_is_invalid_request_with_fields(api: httpx.AsyncClient) -> None:
    r = await api.post("/auth/signin", json={"email": "not-an-email"})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "invalid_request" and body["message"]
    assert {tuple(f["loc"]) for f in body["fields"]} >= {("body", "email"), ("body", "password")}


async def test_wrong_password_is_invalid_credentials(api: httpx.AsyncClient) -> None:
    r = await api.post("/auth/signin", json={"email": "nobody@example.com", "password": "wrong-password"})
    assert r.status_code == 401
    assert r.json()["code"] == "invalid_credentials"
    assert r.headers["www-authenticate"] == "Bearer"


async def test_missing_video_is_not_found(api: httpx.AsyncClient) -> None:
    h = await _user(api)
    r = await api.get("/videos/00000000-0000-0000-0000-000000000000", headers=h)
    assert r.status_code == 404
    assert r.json() == {"code": "not_found", "message": "video not found"}


async def test_bad_cursor_is_typed(api: httpx.AsyncClient) -> None:
    h = await _user(api)
    r = await api.get("/videos?cursor=garbage", headers=h)
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_cursor"
