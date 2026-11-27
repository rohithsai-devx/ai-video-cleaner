"""script_timing (spec A1): numeric timing feedback for the writer before any plan exists.

Agent only and conservative: it fires only when no edit of a block's scenes could carry its clip.
Expected values are literals. A 15 s non-idle scene gives at most 15 / 0.85 = 17.6 s of picture.
"""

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
from app.runs.checks import AGENT_ONLY_CHECKS, SCRIPT_TIMING, recheck, script_timing

SEG = Segment(seg_id="s1", start=0.0, end=15.0, frame_ids=[], active=True)


def _ctx(**update: object) -> SegContext:
    ctx = SegContext(
        seg_id="s1", label="the rule panel", reasoning="r", cuttable=True,
        min_dur=3.0, max_dur=15.0, max_speed=1.5, by="vlm", idle=False,
    )  # fmt: skip
    return ctx.model_copy(update=update)


def _script(words: int) -> Script:
    return Script(
        blocks=[
            ScriptBlock(
                block_id="b1",
                text=" ".join(["word"] * words),
                seg_ids=["s1"],
                source_span=(0.0, 15.0),
                target_min=0.0,
                target_max=15.0,
                est_dur=words / 2.0,
            )  # fmt: skip
        ]
    )


def _check(words: int, clip: float | None, ctx: SegContext, voice: VoiceMode = "ai") -> CheckResult:
    return script_timing(
        _script(words),
        [SEG],
        [ctx],
        voice,
        2.0,
        drops=[],
        clip_seconds=None if clip is None else {"b1": clip},
    )


def test_a_line_longer_than_any_picture_of_its_scenes_gets_seconds_and_words_to_cut() -> None:
    # excel-570 block_03: 48 words measured at 20.2 s over one 15 s scene.
    result = _check(48, 20.2, _ctx())
    assert (result.name, result.passed, result.target) == (SCRIPT_TIMING, False, "script_writer")
    (issue,) = result.issues
    assert issue.where == "b1"
    assert issue.problem == "This line is 2.6 s longer than any picture its scenes can show."
    # (2.6 - MAX_HOLD_S 1 + TIMING_MARGIN_S 1) s at this clip's 48 / 20.2 words/s = 6.2 -> 7 words
    assert issue.fix == (
        "Measured 20.2 s of narration; its scenes give at most 17.6 s of picture even slowed, "
        "so the picture would freeze about 2.6 s. Cut about 7 words."
    )


def test_a_line_the_slowed_picture_can_carry_within_the_hold_limit_passes() -> None:
    assert _check(44, 18.5, _ctx()).passed  # 0.9 s over 17.6 s: within MAX_HOLD_S


def test_an_unmeasured_line_is_judged_on_its_word_estimate() -> None:
    (issue,) = _check(40, None, _ctx()).issues  # 40 words at 2 words/s = 20 s
    assert issue.fix.startswith("About 20 s of narration; its scenes give at most 17.6 s")


def test_a_line_far_shorter_than_the_picture_its_scenes_must_keep_gets_words_to_add() -> None:
    # must_keep 1-14 s cannot be trimmed: 13 s at the scene's 1.5x is 8.7 s of picture at least.
    (issue,) = _check(2, 1.0, _ctx(must_keep=[(1.0, 14.0)])).issues
    assert issue.problem == "This line is 7.7 s shorter than the picture its scenes must keep."
    # (7.7 - DEAD_AIR_S 5 + TIMING_MARGIN_S 1) s at 2 words/s = 7.3 -> 8 words
    assert "voice would go quiet about 7.7 s. Add about 8 words" in issue.fix


def test_a_short_line_over_scenes_the_editor_may_leave_out_passes() -> None:
    # No must_keep: the editor may drop or trim the scene, so a short line is no timing failure yet.
    assert _check(2, 1.0, _ctx(cuttable=False)).passed


def test_the_original_voice_never_fires() -> None:
    assert _check(48, 20.2, _ctx(), voice="original").passed


def test_script_timing_is_agent_only_and_never_in_a_recheck() -> None:
    assert SCRIPT_TIMING in AGENT_ONLY_CHECKS
    plan = EditPlan(
        entries=[EDLEntry(seg_id="s1", src=(0.0, 15.0), action="keep", block_id="b1", reasoning="r")]
    )
    for for_review in (False, True):
        results = recheck(
            _script(48), plan, [_ctx()], TranscriptContext(steps=[], key_terms=[], drops=[]), [], [SEG],
            15.0, "ai", 2.0, for_review=for_review, clip_seconds={"b1": 20.2},
        )  # fmt: skip
        assert SCRIPT_TIMING not in {result.name for result in results}


def test_the_script_stage_runs_script_timing_on_measured_clips() -> None:
    from app.agent.agent import initial_state
    from app.runs.checks import script_checks
    from app.runs.packet import packet_for
    from tests.agent.test_graph import REF, clip, fresh_segment, good_script

    pre = clip()  # one 4 s scene: at most 4.7 s of picture
    state = initial_state(REF, pre, voice="ai").model_copy(
        update={
            "script": good_script(pre),
            "transcript_ctx": TranscriptContext(steps=[], key_terms=[], drops=[]),
            "seg_contexts": [fresh_segment()],
            "clip_seconds": {"b1": 9.0},
        }
    )
    (timing,) = [r for r in script_checks(state, packet_for(state)) if r.name == SCRIPT_TIMING]
    assert not timing.passed and timing.issues[0].problem.startswith("This line is 4.3 s longer")
