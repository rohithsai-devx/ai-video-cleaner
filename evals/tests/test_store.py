from pathlib import Path

import pytest
from harness.store import LocalStore


@pytest.mark.asyncio
async def test_upload_file_round_trips_bytes(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "store")
    src = tmp_path / "clip.bin"
    src.write_bytes(b"frames")
    uri = "gs://eval-local/videos/1/raw.mp4"
    await store.upload_file(uri, src, "video/mp4")
    assert store.download_bytes(uri) == b"frames"
    assert (tmp_path / "store" / "videos" / "1" / "raw.mp4").read_bytes() == b"frames"


def test_missing_object_raises(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "store")
    with pytest.raises(FileNotFoundError):
        store.download_bytes("gs://eval-local/missing.bin")


@pytest.mark.asyncio
async def test_foreign_bucket_is_rejected(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "store")
    src = tmp_path / "clip.bin"
    src.write_bytes(b"x")
    uri = "gs://other-bucket/x"
    assert store.exists_sync(uri) is False
    with pytest.raises(ValueError):
        store.download_bytes(uri)
    with pytest.raises(ValueError):
        await store.upload_file(uri, src, "application/octet-stream")
