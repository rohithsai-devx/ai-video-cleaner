"""hold_bounded: a frozen frame over MAX_HOLD_S fails, routed to the step that can fix it (D4, D6).

Expected values are literals. A 5 s clip over 2 s of picture first extends into unclaimed source of
its own segment; when a cut entry blocks that, it slows to 0.85x (2.35 s of picture) and holds the
last frame for 2.65 s.
"""

import pytest

from app.agent.nodes.orchestrator import _route_target
from app.contracts.enums import VoiceMode
from app.contracts.pipeline import (
    CheckResult,
    EditPlan,
    EDLEntry,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    TranscriptContext,
)
from app.runs.checks import recheck


@pytest.fixture(autouse=True)
def _anchored_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests cover the anchored path; it is off by default (config.anchored_narration)."""
    from app.shared.config import get_settings

    monkeypatch.setattr(get_settings(), "anchored_narration", True)


TRANSCRIPT = TranscriptContext(steps=[], key_terms=[], drops=[])


def _block(block_id: str, seg_id: str, span: tuple[float, float]) -> ScriptBlock:
    return ScriptBlock(
        block_id=block_id, text="open the export dialog", seg_ids=[seg_id], source_span=span,
        target_min=0.0, target_max=10.0, est_dur=2.0,
    )  # fmt: skip


def _ctx(seg_id: str, label: str = "the export dialog") -> SegContext:
    return SegContext(
        seg_id=seg_id, label=label, reasoning="r", cuttable=True,
        min_dur=1.0, max_dur=10.0, max_speed=2.0, by="vlm", idle=False,
    )  # fmt: skip


def _cut(seg_id: str, src: tuple[float, float]) -> EDLEntry:
    return EDLEntry(seg_id=seg_id, src=src, action="cut", reasoning="r")


def _entry(seg_id: str, src: tuple[float, float], block_id: str) -> EDLEntry:
    return EDLEntry(seg_id=seg_id, src=src, action="keep", block_id=block_id, reasoning="r")


def _run(
    segments: list[Segment], blocks: list[ScriptBlock], entries: list[EDLEntry], clips: dict[str, float],
    *, voice: VoiceMode = "ai", for_review: bool = False,
) -> list[CheckResult]:  # fmt: skip
    contexts = [_ctx(seg.seg_id) for seg in segments]
    return [
        result
        for result in recheck(
            Script(blocks=blocks),
            EditPlan(entries=entries),
            contexts,
            TRANSCRIPT,
            [],
            segments,
            20.0,
            voice,
            2.0,
            for_review=for_review,
            clip_seconds=clips,
        )  # fmt: skip
        if result.name == "hold_bounded"
    ]


def _spare_case() -> tuple[list[Segment], list[ScriptBlock], list[EDLEntry]]:
    # The plan keeps 2 s of a 10 s scene and cuts the other 8 s: only the editor can release them.
    seg = Segment(seg_id="s1", start=0.0, end=10.0, frame_ids=[], active=True)
    entries = [_entry("s1", (0.0, 2.0), "b1"), _cut("s1", (2.0, 10.0))]
    return [seg], [_block("b1", "s1", (0.0, 10.0))], entries


def test_t1_unclaimed_source_of_the_scene_covers_the_clip_without_a_hold() -> None:
    # Same scene, but the plan simply kept 2 s: the timeline extends to (0, 5) and nothing holds.
    seg = Segment(seg_id="s1", start=0.0, end=10.0, frame_ids=[], active=True)
    assert _run([seg], [_block("b1", "s1", (0.0, 10.0))], [_entry("s1", (0.0, 2.0), "b1")], {"b1": 5.0}) == []


def _tight_case() -> tuple[list[Segment], list[ScriptBlock], list[EDLEntry]]:
    # The plan keeps the whole 2 s scene: nothing left to keep.
    seg = Segment(seg_id="s2", start=10.0, end=12.0, frame_ids=[], active=True)
    return [seg], [_block("b2", "s2", (10.0, 12.0))], [_entry("s2", (10.0, 12.0), "b2")]


def test_c1_a_hold_with_spare_picture_goes_to_the_video_editor() -> None:
    (result,) = _run(*_spare_case(), {"b1": 5.0})
    assert (result.passed, result.target, result.ref_id) == (False, "video_editor", "b1")
    (issue,) = result.issues
    assert issue.check == "hold_bounded"
    assert issue.fix.startswith("Keep about 2.6 s more of ")


def test_c1_a_hold_without_spare_picture_goes_to_the_script_writer() -> None:
    (result,) = _run(*_tight_case(), {"b2": 5.0})
    assert (result.passed, result.target, result.ref_id) == (False, "script_writer", "b2")
    # 2.65 s hold, aimed TIMING_MARGIN_S (1 s) past MAX_HOLD_S: 2.65 s at this clip's own 0.8 words/s
    assert result.issues[0].fix == "Measured 5 s for 2.4 s of picture; cut about 3 words."


def test_c1_mixed_holds_emit_one_result_per_target() -> None:
    spare_segs, spare_blocks, spare_entries = _spare_case()
    tight_segs, tight_blocks, tight_entries = _tight_case()
    results = _run(
        spare_segs + tight_segs, spare_blocks + tight_blocks, spare_entries + tight_entries,
        {"b1": 5.0, "b2": 5.0},
    )  # fmt: skip
    assert {(r.target, r.ref_id) for r in results} == {("video_editor", "b1"), ("script_writer", "b2")}


def test_a_hold_at_or_under_the_limit_passes() -> None:
    # 2.5 s over 2 s: slowed to 0.85x is 2.35 s, a 0.15 s hold.
    assert _run(*_tight_case(), {"b2": 2.5}) == []


def test_c2_review_choices_are_blocked_by_a_long_hold() -> None:
    (result,) = _run(*_tight_case(), {"b2": 5.0}, for_review=True)
    assert result.passed is False


def test_original_voice_never_fails_hold_bounded() -> None:
    assert _run(*_tight_case(), {"b2": 5.0}, voice="original") == []


def _routed(name: str, target: str) -> str:
    return _route_target(CheckResult(name=name, passed=False, target=target))  # type: ignore[arg-type]


def test_d6_each_check_routes_to_the_step_that_owns_it() -> None:
    from tests.runs.test_checks import _passing_inputs

    script, plan, contexts, transcript, words, segments = _passing_inputs()
    results = recheck(script, plan, contexts, transcript, words, segments, 10.0, "ai", 2.0)
    special = ("fix_options_respected",)  # its target depends on what failed
    routes = {r.name: _route_target(r) for r in results if r.name not in special}
    assert routes == {
        "no_repetition": "script_writer",
        "key_terms_kept": "script_writer",
        "coverage_order": "script_writer",
        "coverage_complete": "script_writer",
        "dead_air": "script_writer",
        "line_on_time": "script_writer",
        "nothing_invented": "script_writer",
        "clean_only": "script_writer",
        "edl_valid": "video_editor",
        "edl_covers_script": "video_editor",
        "cuts_spare_must_keep": "video_editor",
    }
    assert _routed("fix_options_respected", "script_writer") == "transcript_context"
    assert _routed("fix_options_respected", "video_editor") == "video_editor"
    holds = _run(*_spare_case(), {"b1": 5.0}) + _run(*_tight_case(), {"b2": 5.0})
    assert [_route_target(r) for r in holds] == ["video_editor", "script_writer"]
