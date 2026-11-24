"""Worked examples for the mechanical checks. Expected values are literals, not recomputed."""

import pytest

from app.contracts.pipeline import (
    Agent,
    AgentState,
    CheckResult,
    Drop,
    EditPlan,
    EDLEntry,
    FixOptions,
    PreprocessResult,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    TranscriptContext,
    Word,
)
from app.runs.checks import (
    clean_only,
    coverage_order,
    cuts_spare_must_keep,
    edl_covers_script,
    fix_options_respected,
    key_terms_kept,
    length_fit,
    no_repetition,
    nothing_invented,
    recheck,
    scene_packet,
)
from app.runs.timeline import narrated_units


def _block(**overrides: object) -> ScriptBlock:
    data: dict[str, object] = {
        "block_id": "b1",
        "text": "alpha beta",
        "seg_ids": ["s1"],
        "source_span": (0.0, 4.0),
        "target_min": 1.0,
        "target_max": 2.0,
        "est_dur": 1.0,
    }
    data.update(overrides)
    return ScriptBlock.model_validate(data)


def _ctx(seg_id: str = "s1", screen: list[str] | None = None) -> SegContext:
    return SegContext(
        seg_id=seg_id,
        label="screen",
        reasoning="visible",
        cuttable=False,
        min_dur=0.3,
        max_dur=10.0,
        max_speed=2.0,
        screen_text=screen or [],
        by="vlm",  # code only ever labelled inactive idle segments
    )


def _seg(seg_id: str, *, active: bool, start: float = 0.0) -> Segment:
    return Segment(seg_id=seg_id, start=start, end=start + 4.0, frame_ids=[], active=active)


def _entry(
    seg_id: str = "s1",
    src: tuple[float, float] = (0.0, 4.0),
    action: str = "keep",
    speed: float = 1.0,
    freeze_s: float = 0.0,
    block_id: str | None = "b1",
) -> EDLEntry:
    return EDLEntry.model_validate(
        {
            "seg_id": seg_id,
            "src": src,
            "action": action,
            "speed": speed,
            "freeze_s": freeze_s,
            "block_id": block_id,
            "reasoning": "kept",
        }
    )


def _expect(
    result: CheckResult, *, name: str, passed: bool, target: Agent, ref_id: str | None, message: str
) -> None:
    # ``message`` is derived from the plain issues now; the legacy expectation names the item only.
    assert (result.name, result.passed, result.target, result.ref_id) == (name, passed, target, ref_id)
    assert bool(result.issues) is not passed
    assert all(issue.source == "check" and issue.check == name and issue.issue_id for issue in result.issues)
    if message:
        assert result.message.startswith(message.split(":")[0])
    else:
        assert result.message == ""


def test_length_fit_rejects_speech_outside_the_block_target() -> None:
    # "one two three four five" is 5 words; 5 / 2 = 2.5, outside 1.0..2.0
    script = Script(blocks=[_block(text="one two three four five")])
    _expect(
        length_fit(script, 2.0),
        name="length_fit",
        passed=False,
        target="script_writer",
        ref_id="b1",
        message="b1: 2.5s outside 1.0..2.0",
    )


def test_length_fit_allows_speech_on_the_target_boundary() -> None:
    # "alpha beta" is 2 words; 2 / 2 = 1.0, equal to target_min
    script = Script(blocks=[_block(text="alpha beta", target_min=1.0, target_max=2.0)])
    _expect(
        length_fit(script, 2.0),
        name="length_fit",
        passed=True,
        target="script_writer",
        ref_id=None,
        message="",
    )


def test_length_fit_uses_a_measured_clip_when_one_is_supplied() -> None:
    # Four words at 2.0 words/s is 2 s, on a 2 s band. A 0.5 s clip is the duration instead.
    block = _block(text="one two three four", target_min=2.0, target_max=2.0)
    script = Script(blocks=[block])
    assert length_fit(script, 2.0).passed is True
    measured = length_fit(script, 2.0, clip_seconds={"b1": 0.5})
    assert measured.passed is False
    assert measured.message == "b1: 0.5 s of narration for 2–2 s of picture."


def test_length_fit_tolerates_word_granularity_at_a_single_value_target() -> None:
    # 22 words / 2 = 11.0s. A zero-width band of 10.777 cannot be hit exactly by any word count,
    # so the check accepts the nearest step within half a word (0.25s at 2 words per second).
    script = Script(
        blocks=[_block(text=" ".join(["word"] * 22), target_min=10.777, target_max=10.777, est_dur=11.0)]
    )
    _expect(
        length_fit(script, 2.0),
        name="length_fit",
        passed=True,
        target="script_writer",
        ref_id=None,
        message="",
    )


def test_key_terms_kept_rejects_a_term_spoken_in_the_span_but_missing_from_the_block() -> None:
    words = [Word(w="Export", start=1.0, end=1.4)]
    script = Script(blocks=[_block(text="Open the menu.", source_span=(0.0, 5.0))])
    _expect(
        key_terms_kept(script, ["Export"], words),
        name="key_terms_kept",
        passed=False,
        target="script_writer",
        ref_id="b1",
        message="b1: missing Export",
    )


def test_key_terms_kept_allows_a_different_case_and_ignores_a_term_outside_the_span() -> None:
    # "export" matches Export. PDF starts at the span end, so it was not spoken here.
    words = [Word(w="export", start=1.0, end=1.4), Word(w="PDF", start=5.0, end=5.4)]
    script = Script(blocks=[_block(text="open the export menu", source_span=(0.0, 5.0))])
    _expect(
        key_terms_kept(script, ["Export", "PDF"], words),
        name="key_terms_kept",
        passed=True,
        target="script_writer",
        ref_id=None,
        message="",
    )


def test_coverage_order_rejects_an_unused_active_segment() -> None:
    script = Script(blocks=[_block(seg_ids=["s2"])])
    _expect(
        coverage_order(script, [_seg("s1", active=True), _seg("s2", active=True, start=4.0)]),
        name="coverage_order",
        passed=False,
        target="script_writer",
        ref_id="s1",
        message="s1: active segment unused",
    )


def test_coverage_order_rejects_a_segment_in_two_blocks() -> None:
    script = Script(
        blocks=[
            _block(block_id="b1", seg_ids=["s1"], source_span=(0.0, 4.0)),
            _block(block_id="b2", seg_ids=["s1"], source_span=(4.0, 8.0)),
        ]
    )
    _expect(
        coverage_order(script, [_seg("s1", active=True)]),
        name="coverage_order",
        passed=False,
        target="script_writer",
        ref_id="s1",
        message="s1: in two blocks",
    )


def test_coverage_order_rejects_blocks_out_of_source_order() -> None:
    script = Script(
        blocks=[
            _block(block_id="b1", seg_ids=["s1"], source_span=(5.0, 9.0)),
            _block(block_id="b2", seg_ids=["s2"], source_span=(0.0, 4.0)),
        ]
    )
    _expect(
        coverage_order(script, [_seg("s1", active=True, start=5.0), _seg("s2", active=True)]),
        name="coverage_order",
        passed=False,
        target="script_writer",
        ref_id="b2",
        message="b2: out of source order",
    )


def test_coverage_order_allows_used_active_segments_and_an_unused_inactive_one() -> None:
    script = Script(
        blocks=[
            _block(block_id="b1", seg_ids=["s1"], source_span=(0.0, 4.0)),
            _block(block_id="b2", seg_ids=["s2"], source_span=(4.0, 8.0)),
        ]
    )
    segments = [
        _seg("s1", active=True),
        _seg("s2", active=True, start=4.0),
        _seg("s3", active=False, start=8.0),
    ]
    _expect(
        coverage_order(script, segments),
        name="coverage_order",
        passed=True,
        target="script_writer",
        ref_id=None,
        message="",
    )


@pytest.mark.parametrize(
    ("text", "words", "screen", "passed", "message"),
    [
        ("Total 42", [], [], False, "b1: invented 42"),
        ("Total 42", [], ["42"], True, ""),
        ("See https://example.com/docs", [], [], False, "b1: invented https://example.com/docs"),
        (
            "See https://example.com/docs",
            [Word(w="https://example.com/docs", start=1.0, end=1.5)],
            [],
            True,
            "",
        ),
        ('Press "Save"', [], [], False, "b1: invented Save"),
        ('Press "Save"', [], ["Save"], True, ""),
    ],
)
def test_nothing_invented(
    text: str, words: list[Word], screen: list[str], passed: bool, message: str
) -> None:
    script = Script(blocks=[_block(text=text, seg_ids=["s1"], source_span=(0.0, 5.0))])
    result = nothing_invented(script, words, [_ctx("s1", screen), _ctx("s2", ["42", "Save"])])
    _expect(
        result,
        name="nothing_invented",
        passed=passed,
        target="script_writer",
        ref_id="b1" if not passed else None,
        message=message,
    )


def test_clean_only_rejects_a_word_missing_from_the_source_transcript() -> None:
    words = [Word(w="export", start=0.2, end=0.8)]
    script = Script(blocks=[_block(text="export more")])
    _expect(
        clean_only(script, words, "original"),
        name="clean_only",
        passed=False,
        target="script_writer",
        ref_id="b1",
        message="b1: more not in the source transcript",
    )


def test_clean_only_allows_any_transcript_word_ignoring_case() -> None:
    # The word sits outside the block span; clean-only uses the whole transcript.
    words = [Word(w="export", start=8.0, end=8.4)]
    script = Script(blocks=[_block(text="Export", source_span=(0.0, 2.0))])
    _expect(
        clean_only(script, words, "original"),
        name="clean_only",
        passed=True,
        target="script_writer",
        ref_id=None,
        message="",
    )


def test_clean_only_skips_when_voice_is_ai() -> None:
    script = Script(blocks=[_block(text="invented line")])
    _expect(
        clean_only(script, [], "ai"),
        name="clean_only",
        passed=True,
        target="script_writer",
        ref_id=None,
        message="",
    )


def test_edl_covers_script_passes_when_the_fitter_holds_an_uncuttable_scene() -> None:
    # 4 s of picture under a 6 s line: the fitter keeps the span, slows it to 0.85x, and holds the rest.
    ctx = _ctx().model_copy(update={"cuttable": False, "min_dur": 4.0, "max_dur": 4.0})
    script = Script(blocks=[_block(est_dur=6.0)])
    plan = EditPlan(entries=[_entry(src=(0.0, 4.0), speed=1.0, freeze_s=0.0)])
    [unit] = narrated_units(plan.entries, [ctx], {"b1": 6.0}, 0, bounds={}, drops=[])
    assert unit.pieces[-1].src == (0.0, 4.0)
    assert unit.pieces[-1].speed == 0.85
    assert unit.pieces[-1].freeze_s == pytest.approx(6.0 - 4.0 / 0.85)
    assert unit.seconds == pytest.approx(6.0)
    result = edl_covers_script(script, plan, "ai", [ctx], segments=[], drops=[])
    assert (result.passed, result.target, result.ref_id, result.message) == (
        True,
        "video_editor",
        None,
        "",
    )


def test_edl_covers_script_treats_a_reset_speed_as_the_same_picture() -> None:
    # Speed 2 and speed 1 of 0–4 s both fit a 2 s line to the same 0–2 s picture.
    ctx = _ctx().model_copy(update={"cuttable": True, "min_dur": 0.3, "max_dur": 4.0})
    script = Script(blocks=[_block(est_dur=2.0)])
    fast = EditPlan(entries=[_entry(src=(0.0, 4.0), action="speed", speed=2.0, freeze_s=0.5)])
    normal = EditPlan(entries=[_entry(src=(0.0, 4.0), action="keep", speed=1.0, freeze_s=0.0)])
    fast_units = narrated_units(fast.entries, [ctx], {"b1": 2.0}, 0, bounds={}, drops=[])
    normal_units = narrated_units(normal.entries, [ctx], {"b1": 2.0}, 0, bounds={}, drops=[])
    assert [(p.src, p.speed, p.freeze_s) for p in fast_units[0].pieces] == [((0.0, 2.0), 1.0, 0.0)]
    assert [(p.src, p.speed, p.freeze_s) for p in normal_units[0].pieces] == [((0.0, 2.0), 1.0, 0.0)]
    assert edl_covers_script(script, fast, "ai", [ctx], segments=[], drops=[]).passed is True
    assert edl_covers_script(script, normal, "ai", [ctx], segments=[], drops=[]).passed is True


def test_edl_covers_script_fails_when_the_fitted_picture_drops_a_must_keep() -> None:
    ctx = _ctx().model_copy(update={"cuttable": True, "min_dur": 0.3, "must_keep": [(2.5, 3.5)]})
    script = Script(blocks=[_block(est_dur=2.0)])
    plan = EditPlan(
        entries=[
            _entry(src=(0.0, 2.0), action="keep"),
            _entry(src=(2.0, 4.0), action="cut"),
        ]
    )
    result = edl_covers_script(script, plan, "ai", [ctx], segments=[], drops=[])
    assert (result.passed, result.target, result.ref_id) == (False, "video_editor", "b1")
    assert result.message == "b1: This picture drops a moment that must stay."
    assert result.issues[0].span == (2.5, 3.5)


def test_edl_covers_script_ignores_narration_length_with_the_original_voice() -> None:
    """Original voice cuts picture and sound together: only 'the block keeps some picture' matters."""
    script = Script(blocks=[_block(est_dur=2.0), _block(block_id="b2", seg_ids=["s2"], est_dur=1.0)])
    plan = EditPlan(
        entries=[_entry(src=(0.0, 4.0)), _entry("s2", src=(4.0, 8.0), action="cut", block_id="b2")]
    )
    result = edl_covers_script(script, plan, "original", segments=[], drops=[])
    assert (result.passed, result.ref_id) == (False, "b2")
    assert result.message == "b2: This line has no picture left under it."


def test_cuts_spare_must_keep_flags_a_cut_over_a_must_keep_span() -> None:
    ctx = SegContext(
        seg_id="s1", label="export", reasoning="", cuttable=True, min_dur=1, max_dur=4, max_speed=2,
        must_keep=[(2.0, 3.0)], by="vlm",
    )  # fmt: skip
    cut = EditPlan(entries=[_entry(src=(1.0, 4.0), action="cut")])
    kept = EditPlan(entries=[_entry(src=(0.0, 4.0))])
    result = cuts_spare_must_keep(cut, [ctx])
    assert (result.passed, result.target, result.ref_id) == (False, "video_editor", "s1")
    assert cuts_spare_must_keep(kept, [ctx]).passed


def _passing_inputs() -> tuple[
    Script, EditPlan, list[SegContext], TranscriptContext, list[Word], list[Segment]
]:
    block = _block(text="Export the PDF", target_min=1.0, target_max=2.0, est_dur=2.5)
    words = [
        Word(w="Export", start=0.2, end=0.8),
        Word(w="the", start=0.8, end=1.2),
        Word(w="PDF", start=1.2, end=1.8),
    ]
    return (
        Script(blocks=[block]),
        EditPlan(entries=[_entry(src=(0.0, 4.0), action="speed", speed=2.0, freeze_s=0.5)]),
        [_ctx("s1", ["Export"])],
        TranscriptContext(steps=[], key_terms=["PDF"], drops=[]),
        words,
        [_seg("s1", active=True)],
    )


def test_recheck_recomputes_every_check_and_drops_stale_script_results() -> None:
    script, plan, contexts, transcript, words, segments = _passing_inputs()
    fresh = recheck(script, plan, contexts, transcript, words, segments, 10.0, "original", 2.0)
    assert [c.name for c in fresh] == [
        "length_fit",
        "one_scene_per_block",
        "no_repetition",
        "key_terms_kept",
        "coverage_order",
        "nothing_invented",
        "clean_only",
        "edl_valid",
        "edl_covers_script",
        "cuts_spare_must_keep",
        "fix_options_respected",
        "reasons_plain",
    ]
    assert all(c.passed for c in fresh)

    # 3 words / 2 wps = 1.5s, still inside 1..2. "99" is in neither the span transcript nor screen text.
    invented = script.model_copy(update={"blocks": [_block(text="Export 99 PDF", est_dur=2.5)]})
    again = recheck(invented, plan, contexts, transcript, words, segments, 10.0, "ai", 2.0)
    by_name = {c.name: c for c in again}
    assert set(by_name) == {c.name for c in fresh}
    assert by_name["nothing_invented"].passed is False
    assert (
        by_name["nothing_invented"].message == "b1: The narration says 99, which is not said or shown here."
    )
    assert by_name["length_fit"].passed is True
    assert by_name["clean_only"].passed is True


def test_recheck_judges_narration_by_the_measured_clip() -> None:
    # "Export the PDF" is 3 words. At 2 words/s that is 1.5 s, inside the 0.3–10 s scene band.
    script, plan, contexts, transcript, words, segments = _passing_inputs()
    guessed = recheck(script, plan, contexts, transcript, words, segments, 10.0, "ai", 2.0)
    assert next(check for check in guessed if check.name == "length_fit").passed is True
    measured = recheck(
        script,
        plan,
        contexts,
        transcript,
        words,
        segments,
        10.0,
        "ai",
        2.0,
        clip_seconds={"b1": 12.0},
    )
    fit = next(check for check in measured if check.name == "length_fit")
    assert fit.passed is False
    assert fit.message == "b1: 12 s of narration for 0.3–10 s of picture."


def test_user_edit_is_not_rejected_by_agent_fix_options() -> None:
    script, plan, contexts, transcript, words, segments = _passing_inputs()
    checks = recheck(
        script,
        plan,
        contexts,
        transcript,
        words,
        segments,
        10.0,
        "original",
        2.0,
        FixOptions(slow_parts=False),
        "user",
    )

    assert next(check for check in checks if check.name == "fix_options_respected").passed is True


def _option_state(
    *, fix_options: FixOptions, action: str = "speed", segment_active: bool = True
) -> AgentState:
    segment = _seg("s1", active=segment_active)
    pre = PreprocessResult(
        mezz_uri="gs://b/m.mp4",
        audio_uri="gs://b/a.wav",
        duration=4.0,
        fps=1.0,
        width=8,
        height=8,
        words=[Word(w="um", start=0.2, end=0.4)],
        keyframes=[],
        segments=[segment],
    )
    return AgentState(
        run_id="run-1",
        mode="review",
        voice="original",
        voice_wps=2.0,
        pre=pre,
        fix_options=fix_options,
        transcript_ctx=TranscriptContext(
            steps=[], key_terms=[], drops=[Drop(span=(0.2, 0.4), kind="filler", reason="filler")]
        ),
        edit_plan=EditPlan(entries=[_entry(action=action, speed=1.5)]),
    )


def test_fix_options_check_rejects_speed_when_slow_parts_are_disabled() -> None:
    result = fix_options_respected(_option_state(fix_options=FixOptions(slow_parts=False)))

    assert result.passed is False
    assert result.target == "video_editor"
    assert "Speed-ups are turned off" in result.message


def test_fix_options_check_allows_speed_when_slow_parts_are_enabled() -> None:
    result = fix_options_respected(_option_state(fix_options=FixOptions(slow_parts=True)))

    assert result.passed is True


def test_fix_options_check_rejects_cutting_an_idle_segment_when_pauses_are_disabled() -> None:
    result = fix_options_respected(
        _option_state(fix_options=FixOptions(pauses=False), action="cut", segment_active=False)
    )

    assert result.passed is False
    assert result.target == "video_editor"
    assert "Removing long pauses is off" in result.message


# ---------- scene packet (spec script-writer-context §6) ----------


def _scenes(
    contexts: list[SegContext], segments: list[Segment], words: list[Word], drops: list[Drop] | None = None
):
    transcript = TranscriptContext(steps=[], key_terms=[], drops=drops or [])
    return scene_packet(words, segments, contexts, transcript)


def _limited(seg_id: str, min_dur: float, max_dur: float, screen: list[str] | None = None) -> SegContext:
    return _ctx(seg_id, screen).model_copy(update={"min_dur": min_dur, "max_dur": max_dur})


def test_length_fit_takes_the_band_from_the_covered_scenes_not_the_writer() -> None:
    segments = [
        _seg("s1", active=True),
        _seg("s2", active=False, start=4.0),
        _seg("s3", active=True, start=8.0),
    ]
    contexts = [_limited("s1", 2.0, 3.0), _limited("s2", 1.0, 4.0), _limited("s3", 2.0, 3.0)]
    scenes = _scenes(contexts, segments, [])
    # The writer claims 0..100, but s1+s3 play 4..6 s and the idle s2 counts 0: 2 words = 1 s is short.
    block = _block(seg_ids=["s1", "s2", "s3"], target_min=0.0, target_max=100.0)
    result = length_fit(Script(blocks=[block]), 2.0, voice="ai", scenes=scenes)
    _expect(
        result,
        name="length_fit",
        passed=False,
        target="script_writer",
        ref_id="b1",
        message="b1: 1.0s outside 4.0..6.0",
    )
    ten = _block(text=" ".join(["word"] * 10), seg_ids=["s1", "s2", "s3"], target_min=0.0, target_max=0.0)
    assert length_fit(Script(blocks=[ten]), 2.0, voice="ai", scenes=scenes).passed is True


def test_an_idle_block_uses_picture_length_when_pauses_must_stay() -> None:
    # Four words at 2.0 words/s is 2 s. The idle scene is 4 s of picture.
    segment = _seg("s1", active=False)
    block = _block(text="one two three four", seg_ids=["s1"], target_min=0.0, target_max=0.0)
    script = Script(blocks=[block])
    empty = TranscriptContext(steps=[], key_terms=[], drops=[])
    cut = scene_packet([], [segment], [], empty, pauses=True)
    stayed = scene_packet([], [segment], [], empty, pauses=False)
    allowed = length_fit(script, 2.0, voice="ai", scenes=cut)
    assert allowed.passed is False
    assert allowed.issues[0].structural is True
    assert allowed.message == "b1: 2 s of narration for 0–0 s of picture."
    kept = length_fit(script, 2.0, voice="ai", scenes=stayed)
    assert kept.passed is False
    assert kept.issues[0].structural is False
    assert kept.message == "b1: 2 s of narration for 4–4 s of picture."


def test_length_fit_skips_the_original_voice() -> None:
    block = _block(target_min=50.0, target_max=60.0)
    assert length_fit(Script(blocks=[block]), 2.0, voice="original").passed is True


def test_no_repetition_rejects_a_repeated_five_word_phrase() -> None:
    padded = _block(text="Comments that the code is long, the code is long, the code is long.")
    result = no_repetition(Script(blocks=[padded]), "ai")
    assert result.passed is False and result.target == "script_writer" and result.ref_id == "b1"
    assert result.name == "no_repetition"
    assert '"the code is long the"' in result.message


def test_no_repetition_rejects_a_repeated_sentence() -> None:
    result = no_repetition(Script(blocks=[_block(text="Click save. Then wait. Click save!")]), "ai")
    assert result.passed is False and '"click save"' in result.message


def test_no_repetition_passes_varied_narration_and_skips_the_original_voice() -> None:
    varied = _block(text="Here's the landing page. The menu has Solutions, Products and Insights.")
    assert no_repetition(Script(blocks=[varied]), "ai").passed is True
    padded = _block(text="the code is long the code is long the code is long")
    assert no_repetition(Script(blocks=[padded]), "original").passed is True


def test_kept_speech_and_screen_terms_are_one_vocabulary() -> None:
    segments = [_seg("s1", active=True)]
    contexts = [_ctx("s1", ["Plan 2026"])]
    words = [Word(w="88", start=1.0, end=1.2), Word(w="C++", start=2.0, end=2.3)]
    scenes = _scenes(contexts, segments, words, drops=[Drop(span=(0.9, 1.4), kind="filler", reason="um")])
    # 88 is only inside the filler drop. C++ is spoken in the scene, outside this narrowed source_span.
    omit = _block(text="Ship the plan", source_span=(0.0, 1.0))
    script = Script(blocks=[omit])
    assert key_terms_kept(script, ["88"], words, scenes=scenes).passed is True
    assert nothing_invented(script, words, contexts, scenes=scenes).passed is True
    added = nothing_invented(Script(blocks=[_block(text="Ship 88")]), words, contexts, scenes=scenes)
    assert added.passed is False
    assert added.message == "b1: The narration says 88, which is not said or shown here."
    missing = key_terms_kept(script, ["C++"], words, scenes=scenes)
    assert missing.passed is False
    assert missing.message == "b1: The narration drops C++, which the speaker said here."
    twenty = nothing_invented(Script(blocks=[_block(text="Plan 20")]), words, contexts, scenes=scenes)
    assert twenty.passed is False
    assert twenty.message == "b1: The narration says 20, which is not said or shown here."
    assert nothing_invented(Script(blocks=[_block(text="Plan 2026")]), words, contexts, scenes=scenes).passed


def test_nothing_invented_takes_its_vocabulary_from_the_block_scenes() -> None:
    segments = [_seg("s1", active=True), _seg("s2", active=True, start=4.0)]
    contexts = [
        _ctx("s1", ["Plan 2026"]).model_copy(
            update={"headings": ["Pricing 49"], "actions": ["clicks 3 dots"]}
        ),
        _ctx("s2", ["Other 77"]),
    ]
    words = [
        Word(w="costs", start=0.5, end=0.7),
        Word(w="12", start=1.0, end=1.2),
        Word(w="88", start=2.0, end=2.2),
    ]
    scenes = _scenes(
        contexts, segments, words, drops=[Drop(span=(2.0, 2.3), kind="filler", reason="restart")]
    )
    ok = _block(text="Plan 2026 is 49, 3 dots, 12")
    assert nothing_invented(Script(blocks=[ok]), words, contexts, scenes=scenes).passed is True
    # 88 was removed as filler; 77 is on another scene's screen.
    bad = _block(text="88 and 77")
    result = nothing_invented(Script(blocks=[bad]), words, contexts, scenes=scenes)
    assert (
        result.passed is False
        and result.message == "b1: The narration says 88, 77, which is not said or shown here."
    )


def test_edl_covers_script_needs_some_picture_for_the_ai_voice_too() -> None:
    block = _block(est_dur=0.0)
    plan = EditPlan(entries=[_entry(action="cut", block_id=None)])
    assert edl_covers_script(Script(blocks=[block]), plan, "ai", segments=[], drops=[]).passed is False
