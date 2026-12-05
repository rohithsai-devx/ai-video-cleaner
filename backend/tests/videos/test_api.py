"""C-api: routers against the compose Postgres, with a storage double and recorded SSE publishes."""

import asyncio
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.shared.config import MAX_RECORDING_SECONDS, get_settings

# ruff: noqa: F401, F811  (fixtures come from tests.factories and are requested by name)
from tests.factories import (
    PASSWORD,
    FakeStorage,
    _uploaded_video,
    _user,
    api,
    published,
    storage,
    worker_tx,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_video_upload_confirm(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    r = await api.post("/videos", json={"title": "Demo"}, headers=h)
    assert r.status_code == 201
    vid = r.json()["video_id"]
    assert r.json()["upload_url"].startswith("http")
    assert r.json()["poster_upload_url"].startswith("http")
    assert storage.sessions == [storage.raw_uri(vid), storage.poster_uri(vid)]

    r = await api.post(f"/videos/{vid}/uploaded", headers=h)
    assert r.status_code == 409  # object not in storage yet

    storage.objects.add(storage.raw_uri(vid))
    r = await api.post(f"/videos/{vid}/uploaded", json={"duration_s": 61.5}, headers=h)
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "uploaded" and body["duration_s"] == 61.5
    assert "raw_uri" not in body and "gs://" not in r.text
    assert body["poster_url"] is None  # no poster uploaded: the video still confirms

    r = await api.get(f"/videos/{vid}", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "uploaded"

    r = await api.get("/videos", headers=h)
    assert r.status_code == 200 and [v["id"] for v in r.json()["items"]] == [vid]


async def test_concurrent_confirm_creates_one_job(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    vid = (await api.post("/videos", json={}, headers=h)).json()["video_id"]
    raw = storage.raw_uri(vid)
    storage.objects.add(raw)
    confirms = await asyncio.gather(
        api.post(f"/videos/{vid}/uploaded", headers=h),
        api.post(f"/videos/{vid}/uploaded", headers=h),
    )
    assert [r.status_code for r in confirms] == [202, 202]
    ws = confirms[0].json()["workspace_id"]
    async with worker_tx(ws) as conn:
        cur = await conn.execute("select kind, subject_id, cancellable from jobs where video_id = %s", (vid,))
        assert await cur.fetchall() == [("preprocess", uuid.UUID(vid), False)]
        await conn.execute("update videos set status = 'processing' where id = %s", (vid,))
    storage.objects.remove(raw)
    replay = await api.post(f"/videos/{vid}/uploaded", headers=h)
    assert replay.status_code == 202 and replay.json()["status"] == "processing"


async def test_video_poster_url_after_upload(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    vid = (await api.post("/videos", json={}, headers=h)).json()["video_id"]
    storage.objects.update({storage.raw_uri(vid), storage.poster_uri(vid)})
    r = await api.post(f"/videos/{vid}/uploaded", headers=h)
    assert r.status_code == 202, r.text
    assert r.json()["poster_url"] == f"http://fake-play/videos/{vid}/poster.jpg"
    assert r.json()["playback_url"] == f"http://fake-play/videos/{vid}/raw.webm"
    original_params = parse_qs(urlparse(r.json()["original_download_url"]).query)
    assert original_params["response-content-disposition"] == [
        'attachment; filename="untitled-recording-original.webm"'
    ]
    assert (await api.get(f"/videos/{vid}", headers=h)).json()["poster_url"] == r.json()["poster_url"]
    assert (await api.get("/videos", headers=h)).json()["items"][0]["poster_url"] == r.json()["poster_url"]


async def test_video_poster_failures_do_not_fail_upload(
    api: httpx.AsyncClient, storage: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = await _user(api)
    real_session, real_exists = storage.upload_session, storage.exists

    async def flaky_session(uri: str, content_type: str) -> str:
        if uri.endswith("poster.jpg"):
            raise RuntimeError("poster session down")
        return await real_session(uri, content_type)

    async def flaky_exists(uri: str) -> bool:
        if uri.endswith("poster.jpg"):
            raise RuntimeError("poster lookup down")
        return await real_exists(uri)

    monkeypatch.setattr(storage, "upload_session", flaky_session)
    monkeypatch.setattr(storage, "exists", flaky_exists)
    r = await api.post("/videos", json={}, headers=h)
    assert r.status_code == 201 and r.json()["poster_upload_url"] is None
    vid = r.json()["video_id"]
    storage.objects.add(storage.raw_uri(vid))
    r = await api.post(f"/videos/{vid}/uploaded", headers=h)
    assert r.status_code == 202 and r.json()["poster_url"] is None


async def test_video_list_paginates(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    ids = [(await api.post("/videos", json={}, headers=h)).json()["video_id"] for _ in range(3)]
    r = await api.get("/videos", params={"limit": 2}, headers=h)
    page1 = r.json()
    assert len(page1["items"]) == 2 and page1["next_cursor"]
    r = await api.get("/videos", params={"limit": 2, "cursor": page1["next_cursor"]}, headers=h)
    page2 = r.json()
    assert page2["next_cursor"] is None
    assert [v["id"] for v in page1["items"] + page2["items"]] == list(reversed(ids))


async def test_raw_share_and_public_page(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    video = await _uploaded_video(api, h, storage)
    r = await api.post(f"/videos/{video['id']}/shares", json={}, headers=h)
    assert r.status_code == 201, r.text
    slug = r.json()["slug"]
    assert r.json()["url"] == f"{get_settings().frontend_base_url.rstrip('/')}/s/{slug}"
    raw = f"http://fake-play/videos/{video['id']}/raw.webm"
    r = await api.get(f"/s/{slug}")
    assert r.status_code == 200, r.text
    assert r.json() == {"title": "Demo", "playback_url": raw, "poster_url": None}
    v = (await api.get(f"/videos/{video['id']}", headers=h)).json()
    assert v["playback_url"] == raw
    assert v["original_download_url"] == (
        f"{raw}?response-content-disposition=attachment%3B+filename%3D%22demo-original.webm%22"
    )


async def test_other_tenant_gets_404(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    a = await _user(api)
    video = await _uploaded_video(api, a, storage)
    vid = video["id"]
    b = await _user(api)
    calls = [
        ("GET", f"/videos/{vid}", None),
        ("POST", f"/videos/{vid}/uploaded", None),
        ("POST", f"/videos/{vid}/shares", {}),
        ("GET", f"/videos/{vid}/shares", None),
    ]
    for method, path, body in calls:
        r = await api.request(method, path, json=body, headers=b)
        assert r.status_code == 404, (method, path, r.status_code, r.text)
    assert (await api.get("/videos", headers=b)).json()["items"] == []
    assert (await api.get(f"/videos/{vid}", headers=a)).json()["status"] == "uploaded"


async def test_unknown_ids_and_auth(api: httpx.AsyncClient) -> None:
    assert (await api.get(f"/videos/{uuid.uuid4()}")).status_code == 401
    h = await _user(api)
    assert (await api.get(f"/videos/{uuid.uuid4()}", headers=h)).status_code == 404
    assert (await api.get("/s/doesnotexist0")).status_code == 404


async def test_video_rename_delete_and_input_events(api: httpx.AsyncClient) -> None:
    owner = await _user(api)
    other = await _user(api)
    vid = (await api.post("/videos", json={}, headers=owner)).json()["video_id"]
    path = f"/videos/{vid}"
    body = {"source": "extension", "events": [{"t": 1, "kind": "click", "x": 0.5, "y": 0.2}]}
    assert (await api.post(f"{path}/input-events", headers=other, json=body)).status_code == 404
    assert (await api.get(f"{path}/events", headers=other)).status_code == 404
    assert (await api.post(f"{path}/input-events", headers=owner, json=body)).status_code == 204
    renamed = await api.patch(path, headers=owner, json={"title": "Renamed"})
    assert renamed.status_code == 200 and renamed.json()["title"] == "Renamed"
    async with worker_tx(renamed.json()["workspace_id"]) as conn:
        result = await conn.execute(
            "select t, x, y, source, confidence from input_events where video_id = %s", (vid,)
        )
        assert await result.fetchall() == [(1.0, 0.5, 0.2, "extension", 1.0)]
    assert (await api.delete(path, headers=other)).status_code == 404
    assert (await api.delete(path, headers=owner)).status_code == 204
    assert (await api.get(path, headers=owner)).status_code == 404


async def test_uploaded_rejects_bad_self_spans(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    vid = (await api.post("/videos", json={"title": "Spans"}, headers=h)).json()["video_id"]
    storage.objects.add(storage.raw_uri(vid))
    for body in (
        {"duration_s": 20, "self_spans": [[5, 3]]},
        {"duration_s": 20, "self_spans": [[0, 5], [4, 8]]},
        {"duration_s": 20, "self_spans": [[0, 21]]},
        {"duration_s": 30, "self_spans": [[i * 0.4, i * 0.4 + 0.2] for i in range(51)]},
    ):
        r = await api.post(f"/videos/{vid}/uploaded", json=body, headers=h)
        assert r.status_code == 422, body


async def test_uploaded_stores_self_spans(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    vid = (await api.post("/videos", json={"title": "Spans"}, headers=h)).json()["video_id"]
    storage.objects.add(storage.raw_uri(vid))
    spans = [[0, 5], [17, 20]]
    r = await api.post(f"/videos/{vid}/uploaded", json={"duration_s": 20, "self_spans": spans}, headers=h)
    assert r.status_code == 202, r.text
    async with worker_tx(r.json()["workspace_id"]) as conn:
        cur = await conn.execute("select self_spans from videos where id = %s", (vid,))
        row = await cur.fetchone()
    assert row is not None
    assert row[0] == spans


async def test_uploaded_rejects_overlong_recording(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    vid = (await api.post("/videos", json={"title": "Long"}, headers=h)).json()["video_id"]
    storage.objects.add(storage.raw_uri(vid))
    limit = MAX_RECORDING_SECONDS
    r = await api.post(f"/videos/{vid}/uploaded", json={"duration_s": limit + 1}, headers=h)
    assert r.status_code == 422
    r = await api.post(f"/videos/{vid}/uploaded", json={"duration_s": limit}, headers=h)
    assert r.status_code == 202, r.text


async def test_me_returns_user_and_workspaces(api: httpx.AsyncClient) -> None:
    assert (await api.get("/me")).status_code == 401
    h = await _user(api)
    r = await api.get("/me", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["email"].endswith("@example.com") and body["user"]["name"] == "T"
    assert [w["role"] for w in body["workspaces"]] == ["owner"]
    assert set(body["workspaces"][0]) == {"id", "name", "role"}
    other = await _user(api)
    assert (await api.get("/me", headers=other)).json()["user"]["id"] != body["user"]["id"]


async def test_playback_url_is_the_raw_upload(api: httpx.AsyncClient, storage: FakeStorage) -> None:
    h = await _user(api)
    video = await _uploaded_video(api, h, storage)
    vid = video["id"]
    raw = f"http://fake-play/videos/{vid}/raw.webm"
    assert video["playback_url"] == raw  # uploaded, from the confirm response
    assert (await api.get(f"/videos/{vid}", headers=h)).json()["playback_url"] == raw
    assert (await api.get("/videos", headers=h)).json()["items"][0]["playback_url"] == raw


async def test_create_stores_intent_settings_and_capture_surface(api: httpx.AsyncClient) -> None:
    h = await _user(api)
    settings = {
        "voice": {"mode": "original", "voice_id": "ash"},
        "captions": {"enabled": False, "style": "bold"},
    }
    r = await api.post(
        "/videos",
        json={
            "title": "Invite flow",
            "intent": "Show how to invite a teammate",
            "settings": settings,
            "capture_surface": "browser",
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    body = (await api.get(f"/videos/{r.json()['video_id']}", headers=h)).json()
    assert body["intent"] == "Show how to invite a teammate"
    assert body["capture_surface"] == "browser"
    assert body["settings"]["voice"] == {"mode": "original", "voice_id": "ash"}
    assert body["settings"]["cleanup"]["filler"] is True  # omitted groups take their defaults
    assert body["head_version_n"] is None and body["error"] is None
