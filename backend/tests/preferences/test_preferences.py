import httpx

# ruff: noqa: F401, F811
from tests.factories import _user, api, published, storage


async def test_preferences_are_upserted_for_the_caller_only(api: httpx.AsyncClient) -> None:
    first = await _user(api)
    other = await _user(api)
    workspace = (await api.get("/me", headers=first)).json()["workspaces"][0]["id"]
    url = f"/workspaces/{workspace}/preferences"

    defaults = await api.get(url, headers=first)
    assert defaults.status_code == 200
    assert defaults.json()["voice"] == {"mode": "ai", "voice_id": "coral"}
    for mode in ("none", "original"):
        saved = await api.put(url, headers=first, json={"voice": {"mode": mode, "voice_id": "ash"}})
        assert saved.status_code == 200, saved.text
        loaded = await api.get(url, headers=first)
        assert loaded.json()["voice"] == {"mode": mode, "voice_id": "ash"}

    assert (await api.get(url, headers=other)).status_code == 404
    assert (await api.put(url, headers=other, json={})).status_code == 404
    assert (await api.get(url, headers=first)).json()["voice"]["mode"] == "original"
