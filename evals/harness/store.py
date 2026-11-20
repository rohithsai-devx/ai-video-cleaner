"""Local ``gs://eval-local`` bucket. Object keys are paths under ``root``."""

import asyncio
import shutil
from os import PathLike, fspath
from pathlib import Path, PurePosixPath

from google.cloud import storage

from app.shared.storage.gcs import GcsStorage

_BUCKET = "eval-local"


class LocalStore(GcsStorage):
    """Directory-backed ``GcsStorage``: the key builders are inherited, only I/O is local.

    ``gs://eval-local/<key>`` maps to ``root/<key>``. A foreign bucket is refused
    on read and write; ``exists`` on one is false. A missing object raises
    ``FileNotFoundError``. No GCS client is created; signing and upload sessions
    are not supported.
    """

    def __init__(self, root: Path) -> None:
        # Deliberately skips GcsStorage.__init__, which builds a GCS client.
        self.root = Path(root)
        self.bucket_name = _BUCKET
        self.origin = None
        self.emulator_url = None
        self.root.mkdir(parents=True, exist_ok=True)

    def _own_key(self, uri: str) -> str | None:
        key = super()._own_key(uri)
        if key is None:
            return None
        path = PurePosixPath(key)
        if not key or key.endswith("/") or path.is_absolute() or ".." in path.parts:
            return None
        return key

    def local_path(self, uri: str) -> Path:
        """The file that holds ``uri``. Raises ``ValueError`` for anything outside this bucket."""
        key = self._own_key(uri)
        if key is None:
            raise ValueError(f"not an object in bucket {self.bucket_name}: {uri}")
        return self.root / key

    async def exists(self, uri: str) -> bool:
        return await asyncio.to_thread(self.exists_sync, uri)

    def exists_sync(self, uri: str) -> bool:
        key = self._own_key(uri)
        if key is None:
            return False
        return (self.root / key).is_file()

    def download_bytes(self, uri: str) -> bytes:
        path = self.local_path(uri)
        if not path.is_file():
            raise FileNotFoundError(uri)
        return path.read_bytes()

    def put_bytes(self, uri: str, data: bytes, content_type: str) -> None:
        del content_type
        path = self.local_path(uri)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    async def put(self, uri: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(self.put_bytes, uri, data, content_type)

    async def download_to(self, uri: str, path: str | PathLike[str]) -> None:
        await asyncio.to_thread(self._copy_out, self.local_path(uri), Path(fspath(path)), uri)

    async def upload_file(self, uri: str, path: str | PathLike[str], content_type: str) -> None:
        del content_type
        await asyncio.to_thread(self._copy_in, Path(fspath(path)), self.local_path(uri))

    # --- GcsStorage sync internals, made local ------------------------------------------

    def _copy(self, src: str, dst: str) -> None:
        self._copy_in(self.root / src, self.root / dst)

    def _blob(self, key: str) -> storage.Blob:
        raise NotImplementedError("LocalStore has no GCS client")

    def _upload_session(self, key: str, content_type: str) -> str:
        raise NotImplementedError("LocalStore does not issue upload sessions")

    def _sign_all(self, uris: list[str | None], download_names: list[str | None]) -> list[str | None]:
        raise NotImplementedError("LocalStore does not sign URLs")

    def _copy_out(self, src: Path, dest: Path, uri: str) -> None:
        if not src.is_file():
            raise FileNotFoundError(uri)
        shutil.copyfile(src, dest)

    def _copy_in(self, src: Path, dest: Path) -> None:
        if not src.is_file():
            raise FileNotFoundError(src)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
