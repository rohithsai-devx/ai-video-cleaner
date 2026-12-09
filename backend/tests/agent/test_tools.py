"""Section 14 tool contracts with injected local callbacks, never network."""

from app.agent.tools import EditorDeps, FocusEvent, Utterance, editor_tools
from app.contracts.editdoc import Clip, EditDocView, MediaView, SourceMedia, VoiceProgress
from app.contracts.errors import InvalidOp
from app.contracts.jobs import Job
from app.edits.playback import build_playback
from app.edits.schemas import DraftPatched, DraftView, StaleRev, WriteIssues


def test_editor_tools_use_draft_plan_and_typed_dependencies() -> None:
    doc = EditDocView(clips=[Clip(id="c1", src=(10, 14), speed=2)])
    view = DraftView(
        rev=4,
        base_version_id=None,
        dirty=True,
        can_undo=True,
        can_redo=False,
        doc=doc,
        playback=build_playback(doc, mezz_url=""),
        media=MediaView(
            source=SourceMedia(duration=30, w=1920, h=1080),
            voice=VoiceProgress(lines_ready=0, lines_pending=0, lines_failed=0),
        ),
        issues=[],
    )
    seen: list[FocusEvent] = []
    calls: list[tuple[list[float], bool]] = []
    deps = EditorDeps(
        read_draft=lambda: view,
        apply=lambda patch: DraftPatched(
            rev=patch.base_rev + (not patch.dry_run),
            dry_run=patch.dry_run,
            doc=doc,
            playback=view.playback,
            changed=["c1"],
            created=[],
            issues=WriteIssues(introduced=[], existing=[]),
        ),
        look=lambda times, sheet: calls.append((times, sheet)) or ["image"],
        speak=lambda text, voice: 2.4,
        utterances=lambda: [Utterance(id="u1", start=10.2, end=11.2, text="Open Members")],
        focus=seen.append,
        job_status=lambda id: Job(
            id=id, kind="render", subject_id="render", status="running", pct=50, cancellable=True
        ),
        cancel_job=lambda id: "not_cancellable",
    )
    tools = {item.name: item for item in editor_tools(deps)}
    assert tools["get_draft"].invoke({})["rev"] == 4
    assert (
        tools["apply_ops"].invoke(
            {"base_rev": 4, "ops": [{"op": "clip.rename", "clip_id": "c1", "label": "Open"}]}
        )["rev"]
        == 5
    )
    assert (
        tools["apply_ops"].invoke(
            {"base_rev": 4, "ops": [{"op": "clip.rename", "clip_id": "c1", "label": "Open"}], "dry_run": True}
        )["rev"]
        == 4
    )
    assert tools["check_draft"].invoke({}) == []
    assert tools["map_time"].invoke({"src_t": 12}) == {"src_t": 12.0, "out_t": 1.0, "clip_id": "c1"}
    assert tools["map_time"].invoke({"src_t": 2})["out_t"] is None
    assert tools["map_time"].invoke({"out_t": 1})["src_t"] == 12
    assert tools["find_speech"].invoke({"text": "MEMBERS"})[0]["out"] == (0.1, 0.6)
    assert tools["look"].invoke({"out_t": [0.2], "sheet": True}) == ["image"]
    assert calls == [([0.2], True)]
    assert len(tools["list_voices"].invoke({})) == 3
    assert tools["speak_test"].invoke({"text": "Hello", "voice_id": "coral"}) == {"dur": 2.4}
    assert tools["focus"].invoke({"id": "c1", "label": "The cut"})["out_t"] == 0
    assert seen[0].label == "The cut"
    assert tools["job_status"].invoke({"job_id": "j1"})["pct"] == 50
    assert tools["cancel_job"].invoke({"job_id": "j1"}) == {"error": "not_cancellable"}


def test_apply_ops_reports_invalid_op_without_writing() -> None:
    doc = EditDocView(clips=[])
    view = DraftView(
        rev=1,
        base_version_id=None,
        dirty=False,
        can_undo=False,
        can_redo=False,
        doc=doc,
        playback=build_playback(doc, mezz_url=""),
        media=MediaView(
            source=SourceMedia(duration=1, w=1, h=1),
            voice=VoiceProgress(lines_ready=0, lines_pending=0, lines_failed=0),
        ),
        issues=[],
    )
    answers: list[InvalidOp | StaleRev] = [InvalidOp(index=0, message="no clip")]
    deps = EditorDeps(
        read_draft=lambda: view,
        apply=lambda patch: answers[0],
        look=lambda times, sheet: [],
        speak=lambda text, voice: 0,
        utterances=lambda: [],
        focus=lambda event: None,
        job_status=lambda id: Job(
            id=id, kind="voice", subject_id="v", status="done", pct=100, cancellable=False
        ),
        cancel_job=lambda id: "not_cancellable",
    )
    tools = {item.name: item for item in editor_tools(deps)}
    result = tools["apply_ops"].invoke({"base_rev": 1, "ops": [{"op": "clip.delete", "clip_id": "missing"}]})
    assert result == {"error": "invalid_op", "index": 0, "message": "no clip"}
    answers[0] = StaleRev(rev=9, conflicts=[], draft=view, message="the draft changed")
    stale = tools["apply_ops"].invoke({"base_rev": 1, "ops": [{"op": "clip.delete", "clip_id": "missing"}]})
    assert stale["error"] == "stale_rev"
    assert stale["rev"] == 9
    assert stale["conflicts"] == []
