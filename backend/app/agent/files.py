"""A virtual, read-only view of one recording's context, skills, and current draft."""

import base64
import json
from collections.abc import Callable
from pathlib import Path

from deepagents.backends import StateBackend
from deepagents.backends.protocol import (
    DeleteResult,
    EditResult,
    FileData,
    FileDownloadResponse,
    FileUploadResponse,
    WriteResult,
)

from app.contracts.editdoc import EditDocView

_SKILLS = {
    f"/skills/{path.parent.name}/SKILL.md": path.read_text()
    for path in sorted((Path(__file__).parent / "skills").glob("*/SKILL.md"))
}


class ContextFiles(StateBackend):
    """Expose only the four documented paths; no caller can mutate context through fs."""

    def __init__(
        self,
        index: Callable[[], str],
        notes: Callable[[], str],
        frames: Callable[[str], bytes | None],
        draft: Callable[[], EditDocView],
    ) -> None:
        super().__init__()
        self._index = index
        self._notes = notes
        self._frames = frames
        self._draft = draft

    def _file(self, path: str) -> FileData | None:
        content: str
        encoding = "utf-8"
        if path in _SKILLS:
            content = _SKILLS[path]
        elif path == "/context/index.json":
            content = self._presented_index()
        elif path == "/context/notes.json":
            content = self._notes()
        elif path == "/edit/doc.json":
            content = json.dumps(self._draft().model_dump(mode="json", by_alias=True))
        elif path.startswith("/context/frames/") and path.endswith(".jpg"):
            name = path.removeprefix("/context/frames/").removesuffix(".jpg")
            if not name or "/" in name or name in {".", ".."}:
                return None
            image = self._frames(name)
            if image is None:
                return None
            content = base64.b64encode(image).decode("ascii")
            encoding = "base64"
        else:
            return None
        return FileData(content=content, encoding=encoding)

    def _presented_index(self) -> str:
        """Virtual paths the agent can read, with notes merged in. The stored index stays immutable."""
        raw = json.loads(self._index())
        if not isinstance(raw, dict):
            return self._index()
        frames = raw.get("frames")
        if isinstance(frames, dict):
            for name, meta in frames.items():
                if isinstance(name, str) and isinstance(meta, dict):
                    meta["path"] = f"/context/frames/{name}.jpg"
        try:
            notes = json.loads(self._notes() or "{}")
        except json.JSONDecodeError:
            notes = {}
        if isinstance(notes, dict) and notes:
            raw["notes"] = notes
        return json.dumps(raw)

    def _read_files(self) -> dict[str, FileData]:
        # Frame names are discovered from the immutable index, never by probing storage.
        index = json.loads(self._index())
        frame_names = index.get("frames", {})
        paths = ["/context/index.json", "/context/notes.json", "/edit/doc.json", *_SKILLS]
        if isinstance(frame_names, dict):
            paths.extend(
                f"/context/frames/{name}.jpg"
                for name in frame_names
                if isinstance(name, str) and name and "/" not in name
            )
        return {path: data for path in paths if (data := self._file(path)) is not None}

    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error="read-only context: use apply_ops to change the draft")

    def edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:
        return EditResult(error="read-only context: use apply_ops to change the draft")

    def delete(self, file_path: str) -> DeleteResult:
        return DeleteResult(error="read-only context")

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return [FileUploadResponse(path=path, error="permission_denied") for path, _ in files]

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return [
            FileDownloadResponse(
                path=path,
                content=base64.b64decode(data["content"])
                if (data := self._file(path)) is not None and data["encoding"] == "base64"
                else (data["content"].encode() if data is not None else None),
                error=None if data is not None else "file_not_found",
            )
            for path in paths
        ]
