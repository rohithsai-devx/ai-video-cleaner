"""The virtual context has no host filesystem and cannot persist changes."""

import base64
import json

from app.agent.files import ContextFiles
from app.contracts.editdoc import EditDocView


def test_context_reads_binary_frames_and_live_draft_without_a_write_path() -> None:
    doc = EditDocView(clips=[])
    files = ContextFiles(
        lambda: '{"frames":{"f0041":{"t":41}}}',
        lambda: '{"40-45":"The dialog opens."}',
        lambda name: b"\xff\xd8\xff" if name == "f0041" else None,
        lambda: doc,
    )
    index = json.loads(files.read("/context/index.json").file_data["content"])  # type: ignore[index]
    assert index["frames"]["f0041"]["t"] == 41
    assert index["frames"]["f0041"]["path"] == "/context/frames/f0041.jpg"
    assert index["notes"]["40-45"] == "The dialog opens."
    assert files.read("/context/frames/f0041.jpg").file_data == {  # type: ignore[reportOptionalSubscript]
        "content": base64.b64encode(b"\xff\xd8\xff").decode(),
        "encoding": "base64",
    }
    assert files.read("/context/notes.json").file_data["encoding"] == "utf-8"  # type: ignore[index]
    assert json.loads(files.read("/edit/doc.json").file_data["content"])["schema"] == 1  # type: ignore[index]
    assert files.read("/context/frames/../index.json").error
    assert files.read("/other/path").error
    assert files.write("/context/notes.json", "bad").error
    assert files.edit("/edit/doc.json", "clips", "bad").error
    assert files.delete("/context").error
    assert files.upload_files([("/context/index.json", b"bad")])[0].error == "permission_denied"
    assert files.download_files(["/context/frames/f0041.jpg"])[0].content == b"\xff\xd8\xff"
    skills = files.ls("/skills/").entries or []
    assert any(entry["path"] == "/skills/first-draft/" and entry["is_dir"] for entry in skills)
    bodies = {
        name: files.read(f"/skills/{name}/SKILL.md").file_data["content"]  # type: ignore[index]
        for name in ("first-draft", "voice-fit", "captions", "zoom-and-cursor")
    }
    assert "clip.trim" in bodies["first-draft"] and "look" in bodies["first-draft"]
    assert "speak_test" in bodies["voice-fit"] and "line.add" in bodies["voice-fit"]
    assert "captions.set" in bodies["captions"]
    assert "zoom.upsert" in bodies["zoom-and-cursor"]
    assert {entry["path"] for entry in files.ls("/context").entries or []} == {
        "/context/frames/",
        "/context/index.json",
        "/context/notes.json",
    }
