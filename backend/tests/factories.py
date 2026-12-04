"""Shared test helpers: fake storage, tenant users, worker transactions, and video fixtures."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlencode

import httpx
import psycopg
import pytest
from pydantic import BaseModel

import app.shared.events
from app.main import create_app
from app.shared.config import get_settings
from app.shared.storage import get_storage

pytestmark = pytest.mark.asyncio(loop_scope="session")


PASSWORD = "correct horse battery"


class FakeStorage:
    """Stands in for GcsStorage: objects are gs:// URIs, as the API passes them."""

    bucket_name = "test-bucket"

    def __init__(self) -> None:
        self.objects: set[str] = set()
        self.blobs: dict[str, bytes] = {}
        self.sessions: list[str] = []

    def raw_uri(self, video_id: Any) -> str:
        return f"gs://{self.bucket_name}/videos/{video_id}/raw.webm"

    def poster_uri(self, video_id: Any) -> str:
        return f"gs://{self.bucket_name}/videos/{video_id}/poster.jpg"

    def mezz_uri(self, video_id: Any) -> str:
        return f"gs://{self.bucket_name}/videos/{video_id}/pre/mezz.mp4"

    def audio_uri(self, video_id: Any) -> str:
        return f"gs://{self.bucket_name}/videos/{video_id}/pre/audio.wav"

    def download_bytes(self, uri: str) -> bytes:
        return self.blobs[uri]

    async def upload_session(self, uri: str, content_type: str) -> str:
        self.sessions.append(uri)
        return f"http://fake-upload/{uri}"

    async def exists(self, uri: str) -> bool:
        return uri in self.objects

    async def sign(
        self, *uris: str | None, download_names: list[str | None] | None = None
    ) -> list[str | None]:
        names = download_names if download_names is not None else [None] * len(uris)
        if len(names) != len(uris):
            raise ValueError("download_names must contain one entry per URI")
        signed = []
        for uri, name in zip(uris, names, strict=True):
            if uri not in self.objects:
                signed.append(None)
                continue
            url = f"http://fake-play/{uri.partition('://')[2].partition('/')[2]}"
            if name is not None:
                url += "?" + urlencode({"response-content-disposition": f'attachment; filename="{name}"'})
            signed.append(url)
        return signed


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, BaseModel]]:
    calls: list[tuple[str, str, BaseModel]] = []

    async def fake_publish(video_id: Any, event: str, payload: BaseModel) -> None:
        calls.append((str(video_id), event, payload))

    monkeypatch.setattr(app.shared.events, "publish", fake_publish)
    return calls


@pytest.fixture
async def api(storage: FakeStorage, published: list[Any]) -> AsyncIterator[httpx.AsyncClient]:
    application = create_app(manage_pool=False)
    application.dependency_overrides[get_storage] = lambda: storage
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _user(c: httpx.AsyncClient) -> dict[str, str]:
    email = f"u-{uuid.uuid4().hex[:12]}@example.com"
    r = await c.post("/auth/signup", json={"email": email, "password": PASSWORD, "name": "T"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@asynccontextmanager
async def worker_tx(workspace_id: str) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
    """Act as app_worker for one workspace, the way real workers do."""
    url = get_settings().database_url_worker
    assert url, "DATABASE_URL_WORKER must be set"
    async with await psycopg.AsyncConnection.connect(url) as conn:
        async with conn.transaction():
            await conn.execute("select set_config('app.workspace_id', %s, true)", (workspace_id,))
            yield conn


async def _uploaded_video(c: httpx.AsyncClient, h: dict[str, str], storage: FakeStorage) -> dict[str, Any]:
    r = await c.post("/videos", json={"title": "Demo"}, headers=h)
    assert r.status_code == 201, r.text
    vid = r.json()["video_id"]
    storage.objects.add(storage.raw_uri(vid))
    r = await c.post(f"/videos/{vid}/uploaded", json={"duration_s": 62.0}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()
