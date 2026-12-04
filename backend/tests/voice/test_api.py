"""GET /voices serves the static voice catalog."""

import httpx
import pytest

# ruff: noqa: F401, F811  (fixtures come from tests.factories and are requested by name)
from tests.factories import _user, api, published, storage

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_voice_catalog(api: httpx.AsyncClient) -> None:
    h = await _user(api)
    r = await api.get("/voices", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    ids = [v["id"] for v in body["voices"]]
    assert body["default_voice_id"] in ids
    assert all(v["sample_url"].startswith("/voice-samples/") for v in body["voices"])
    assert all(2.0 < v["wps"] < 4.5 for v in body["voices"])  # measured from the samples
