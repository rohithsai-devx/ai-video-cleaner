"""Case building from a fixture GUIDE metadata dir. No network, ffmpeg, or model calls."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from cut import build_cases, select

V = "Figma_A_Task_1_8_1"
W = "Google_Sheets_B_Task_2_9_3"


def _guide(root: Path) -> Path:
    (root / "videos").mkdir(parents=True)
    (root / "annotations").mkdir()
    (root / "transcriptions").mkdir()
    (root / "tasks").mkdir()
    (root / "videos" / "video_urls.csv").write_bytes(
        b"video_id,file_name\r\nFigma_A_Task_1_8_1,https://cdn.example/screens/Figma_A_Task_1_8_1_video.mp4\r\n"
        b"Google_Sheets_B_Task_2_9_3,https://cdn.example/screens/Google_Sheets_B_Task_2_9_3_video.mp4\r\n"
    )
    labels = [
        {"video_id": V, "start_time": 0, "end_time": 30, "label": "Waiting and Monitoring"},
        {"video_id": V, "start_time": 30, "end_time": 90, "label": "Performing Actions"},
        {"video_id": V, "start_time": 90, "end_time": 100, "label": "Frustration"},
        {"video_id": V, "start_time": 100, "end_time": 150, "label": "Assessment"},
        # Google_Sheets_B_Task_2_9_3 has no work, so it never yields a window.
        {"video_id": W, "start_time": 0, "end_time": 150, "label": "Waiting and Monitoring"},
    ]
    (root / "annotations" / "1_taxonomy_annotations.json").write_text(json.dumps(labels))
    sentences = [
        {"start": 31.0, "end": 35.0, "sentence": "Now I export the frame as a PNG with Figma."},
        {"start": 36.0, "end": 36.2, "sentence": "Um."},
        {"start": 40.0, "end": 44.0, "sentence": "So I will export this frame for the task."},
        {"start": 45.0, "end": 49.0, "sentence": "So I will export it again to be safe."},
        {"start": 120.0, "end": 140.0, "sentence": "That looks right. The prototype is shared."},
    ]
    (root / "transcriptions" / "transcripts_Figma_A_Task_1_8_1.json").write_text(json.dumps(sentences))
    # Real GUIDE brief shape: "### Task Goal" then "### Goal Description"; no video ids inside.
    (root / "tasks" / "Figma_A_Task_1.md").write_text(
        "### Task Goal\nExport a prototype frame.\n\n"
        "### Goal Description\nWith this task, export the frame and share the prototype.\n\n"
        "### Requirements\n- Use the frame\n"
    )
    (root / "tasks" / "Google_Sheets_B_Task_2.md").write_text("### Task Goal\nWrite a budget sheet.\n")
    return root


def test_urls_have_crlf_stripped(tmp_path: Path) -> None:
    urls = build_cases.read_urls(_guide(tmp_path / "g") / "videos" / "video_urls.csv")
    assert urls == {
        "Figma_A_Task_1_8_1": "https://cdn.example/screens/Figma_A_Task_1_8_1_video.mp4",
        "Google_Sheets_B_Task_2_9_3": "https://cdn.example/screens/Google_Sheets_B_Task_2_9_3_video.mp4",
    }


def test_build_writes_valid_cases_and_manifest(tmp_path: Path) -> None:
    guide = _guide(tmp_path / "g")
    evals = tmp_path / "evals"
    (evals).mkdir()
    (evals / "manifest.yaml").write_text("set: guide-v1\ncases: []\n")
    cuts: list[list[str]] = []
    written = build_cases.build(guide, evals_root=evals, cut=cuts.append)

    assert written == ["figma-Figma_A_Task_1_8_1-0"]
    assert cuts and cuts[0][:2] == ["ffmpeg", "-y"]
    assert "https://cdn.example/screens/Figma_A_Task_1_8_1_video.mp4" in cuts[0]
    assert cuts[0][-1] == str(evals / "data" / "clips" / "figma-Figma_A_Task_1_8_1-0.mp4")

    doc = yaml.safe_load((evals / "cases" / "figma-Figma_A_Task_1_8_1-0" / "case.yaml").read_text())
    select.validate_case(doc)
    assert doc["source"]["kind"] == "guide"
    assert doc["source"]["url"] == "https://cdn.example/screens/Figma_A_Task_1_8_1_video.mp4"
    assert doc["source"]["app"] == "Figma"
    assert doc["voice"] == "ai"
    assert [0.0, 30.0] in doc["must_go"]
    assert [36.0, 36.2] in doc["must_go"]  # a sentence under 0.4 s
    assert [45.0, 49.0] in doc["must_go"]  # repeats the previous first four words
    assert doc["must_keep"] == [[30.0, 90.0], [100.0, 150.0]]
    # Distinctive brief terms only: no "this", "with", "task".
    assert doc["must_say"] == ["export", "prototype", "frame", "share"]
    assert (evals / "cases" / "figma-Figma_A_Task_1_8_1-0" / "candidates.json").is_file()

    manifest = yaml.safe_load((evals / "manifest.yaml").read_text())
    assert manifest["set"] == "guide-v1"
    assert manifest["cases"] == ["figma-Figma_A_Task_1_8_1-0"]


def test_drafter_is_injected_and_cannot_invent_spans(tmp_path: Path) -> None:
    guide = _guide(tmp_path / "g")
    evals = tmp_path / "evals"
    seen: list[dict[str, Any]] = []

    def fake(payload: dict[str, Any]) -> dict[str, Any]:
        seen.append(payload)
        return {
            "must_go": [[0.0, 30.0], [200.0, 210.0]],  # the second is outside every candidate
            "must_keep": [[30.0, 90.0]],
            "must_say": ["export", "invented"],
        }

    build_cases.build(guide, evals_root=evals, cut=None, drafter=fake)
    assert len(seen) == 1
    doc = yaml.safe_load((evals / "cases" / "figma-Figma_A_Task_1_8_1-0" / "case.yaml").read_text())
    assert doc["must_go"] == [[0.0, 30.0]]
    assert doc["must_keep"] == [[30.0, 90.0]]
    assert doc["must_say"] == ["export"]


def test_drafter_that_empties_must_keep_is_rejected(tmp_path: Path) -> None:
    guide = _guide(tmp_path / "g")
    evals = tmp_path / "evals"

    def fake(_payload: dict[str, Any]) -> dict[str, Any]:
        return {"must_go": [[0.0, 30.0]], "must_keep": [], "must_say": []}

    assert build_cases.build(guide, evals_root=evals, cut=None, drafter=fake) == []
    assert not (evals / "cases" / "figma-Figma_A_Task_1_8_1-0").exists()


def test_must_say_drops_generic_words() -> None:
    found = select.propose_candidates(
        [],
        [select.Sentence(0, 2, "this task with that export button")],
        "This task",
        "With that export button",
    )
    assert found.must_say == ("export", "button")


def test_main_requires_a_guide_dir(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        build_cases.main([str(tmp_path / "missing")])


def test_video_maps_to_its_task_file_by_stem(tmp_path: Path) -> None:
    briefs = build_cases.read_briefs(_guide(tmp_path / "g") / "tasks")
    sheets = build_cases.brief_for("Google_Sheets_B_Task_2_9_3", briefs)
    assert sheets is not None and sheets.app == "Google Sheets"
    assert build_cases.brief_for("Figma_A_Task_1_8_1", briefs) is not None
    # Task_1 must not claim a Task_12 video, and an unknown app maps to nothing.
    assert build_cases.brief_for("Figma_A_Task_12_8_1", briefs) is None
    assert build_cases.brief_for("Canva_A_Task_1_8_1", briefs) is None


def test_brief_title_and_paragraph_come_from_section_bodies(tmp_path: Path) -> None:
    [figma] = [b for b in build_cases.read_briefs(_guide(tmp_path / "g") / "tasks") if b.app == "Figma"]
    assert figma.title == "Export a prototype frame."
    assert figma.paragraph == "With this task, export the frame and share the prototype."


def test_sentence_cut_by_the_window_edge_is_not_a_short_must_go() -> None:
    window = select.Window(video_id="v", start_s=10.0, end_s=130.0, wasted_s=0.0, work_s=120.0, score=1.0)
    brief = build_cases.Brief("Figma", "Export", "", "", "Figma_A_Task_1")
    # A 4 s sentence ending 0.2 s into the window would look 0.2 s long if clipped.
    sentences = [select.Sentence(6.2, 10.2, "Long sentence that started before.")]
    labels = [select.Label(10.0, 130.0, "Performing Actions")]
    found = build_cases.clip_candidates(window, labels, sentences, brief)
    assert found.must_go == ()


def test_must_say_skips_terms_heard_only_in_a_must_go_span() -> None:
    found = select.propose_candidates(
        [select.Label(10.0, 20.0, "Waiting and Monitoring")],
        [select.Sentence(12, 14, "music licensing reimagined"), select.Sentence(30, 32, "export the frame")],
        "Music export",
        "",
    )
    assert found.must_say == ("export",)


def test_short_sentence_at_clip_end_is_not_a_must_go() -> None:
    sentences = [select.Sentence(5.0, 5.3, "Um."), select.Sentence(142.08, 142.45, "ALT")]
    found = select.propose_candidates([], sentences, "", "", clip_end_s=142.47)
    assert found.must_go == ((5.0, 5.3),)


def test_label_clipped_to_a_sliver_by_the_window_is_dropped() -> None:
    window = select.Window(video_id="v", start_s=10.0, end_s=130.0, wasted_s=0.0, work_s=120.0, score=1.0)
    brief = build_cases.Brief("Figma", "Export", "", "", "Figma_A_Task_1")
    labels = [
        select.Label(20.0, 40.0, "Performing Actions"),
        select.Label(129.3, 140.0, "Performing Actions"),  # 0.7 s left inside the window
    ]
    found = build_cases.clip_candidates(window, labels, [], brief)
    assert found.must_keep == ((10.0, 30.0),)
