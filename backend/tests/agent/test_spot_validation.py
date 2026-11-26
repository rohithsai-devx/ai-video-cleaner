"""Spot fixes are validated with the review recheck before the agent offers them.

A fix is dropped when applying it would open an issue the draft does not already have, so a
viewer can never pick an option that fails a mechanical check. Pure code, no model, no I/O.
"""

from typing import Any, Literal

import pytest
from pydantic import ValidationError

from app.agent.nodes.spot_writer import FixIdea, SpotIdea, SpotIdeas, _open_pairs, _spots, _with_patch
from app.contracts.pipeline import (
    AgentState,
    BlockPatch,
    CheckResult,
    EditPlan,
    EDLEntry,
    EDLEntryPatch,
    Fix,
    FixOptions,
    FixPatch,
    Keyframe,
    PreprocessResult,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    Spot,
    TranscriptContext,
    Word,
)
from app.runs import review
from app.runs.checks import recheck

BAND = (7.0, 9.8)  # narration seconds the scene can play
WPS = 2.0  # words per second of the AI voice
# 19 words -> 9.5 s of narration: inside the 7–9.8 s band. The fitter holds the 9.8 s picture.
FITTING = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau"
# 33 words -> 16.5 s: the uncuttable picture freezes 5 s at its end, so only hold_bounded fails.
OVER_LONG = FITTING + " upsilon phi chi psi omega aleph beth gimel daleth he vav zayin heth teth"
# 20 words -> 10.0 s: a reworded line that fits the picture.
REWORDED = FITTING + " upsilon"


def _pre() -> PreprocessResult:
    return PreprocessResult(
        mezz_uri="gs://b/m.mp4",
        audio_uri="gs://b/a.wav",
        duration=9.8,
        fps=1.0,
        width=8,
        height=8,
        words=[Word(w="alpha", start=0.2, end=0.4), Word(w="beta", start=0.5, end=0.7)],
        keyframes=[Keyframe(frame_id="f1", t=0.2, uri="gs://b/f1.jpg", diff=0.42)],
        segments=[Segment(seg_id="s1", start=0.0, end=9.8, frame_ids=["f1"], active=True)],
    )


def _context() -> SegContext:
    return SegContext(
        seg_id="s1",
        label="the export dialog",
        reasoning="shown",
        cuttable=False,
        min_dur=BAND[0],
        max_dur=BAND[1],
        max_speed=2.0,
        by="vlm",
    )


def _state(text: str = FITTING, **update: Any) -> AgentState:
    script = Script(
        blocks=[
            ScriptBlock(
                block_id="b1",
                text=text,
                seg_ids=["s1"],
                source_span=(0.0, 9.8),
                target_min=BAND[0],
                target_max=BAND[1],
                est_dur=len(text.split()) / WPS,
            )
        ]
    )
    plan = EditPlan(
        entries=[
            EDLEntry(
                seg_id="s1",
                src=(0.0, 9.8),
                action="keep",
                speed=1.0,
                block_id="b1",
                reasoning="kept",
            )
        ]
    )
    state = AgentState(
        run_id="r1",
        mode="review",
        voice="ai",
        voice_wps=WPS,
        pre=_pre(),
        fix_options=FixOptions(),
        seg_contexts=[_context()],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        script=script,
        edit_plan=plan,
    )
    return state.model_copy(update=update)


def _spot_idea(*fixes: FixIdea) -> SpotIdea:
    return SpotIdea(span=(0.0, 9.8), question="Keep the warning?", fixes=list(fixes))


def _block_fix(text: str, label: str = "Keep the warning") -> FixIdea:
    return FixIdea(label=label, patch=FixPatch(block=BlockPatch(block_id="b1", text=text)))


def _entry_fix(action: Literal["keep", "cut", "speed"] = "keep", speed: float = 1.0) -> FixIdea:
    return FixIdea(
        label="Speed this part up",
        patch=FixPatch(entry=EDLEntryPatch(seg_id="s1", action=action, speed=speed)),
    )


def _offered(spot: Spot) -> list[Fix]:
    """The agent's own fixes, without the "Keep as is" that code adds."""
    return [fix for fix in spot.fixes if fix.by == "agent"]


def _keep(label: str = "Leave it") -> FixIdea:
    return FixIdea(label=label, patch=FixPatch())


def _draft(state: AgentState) -> tuple[Script, EditPlan]:
    """The state's current draft, narrowed: the tests always build one."""
    assert state.script is not None and state.edit_plan is not None
    return state.script, state.edit_plan


def _rechecked(state: AgentState, script: Script, plan: EditPlan) -> list[CheckResult]:
    assert state.transcript_ctx is not None
    return recheck(
        script,
        plan,
        state.seg_contexts,
        state.transcript_ctx,
        state.pre.words,
        state.pre.segments,
        state.pre.duration,
        state.voice,
        state.voice_wps,
        state.fix_options,
        for_review=True,
    )


def test_an_over_long_fix_is_dropped_and_takes_its_spot_with_it() -> None:
    state = _state()
    assert _open_pairs(state, *_draft(state)) == set()  # a clean base allows nothing new

    script, plan = _with_patch(state, _block_fix(OVER_LONG).patch)
    hold = next(check for check in _rechecked(state, script, plan) if check.name == "hold_bounded")
    assert hold.issues[0].problem == "The picture freezes for 5 s while the narration finishes."
    covers = next(check for check in _rechecked(state, script, plan) if check.name == "edl_covers_script")
    assert covers.passed is True

    assert _spots(state, SpotIdeas(spots=[_spot_idea(_block_fix(OVER_LONG))])) == []


def test_a_speed_the_fitter_resets_stays_offered() -> None:
    state = _state()
    spots = _spots(state, SpotIdeas(spots=[_spot_idea(_entry_fix(action="speed", speed=2.0))]))

    assert len(spots) == 1 and len(_offered(spots[0])) == 1
    entry = spots[0].fixes[0].patch.entry
    assert entry is not None and entry.speed == 2.0


def test_a_fix_that_fits_survives() -> None:
    state = _state()
    ideas = SpotIdeas(spots=[_spot_idea(_block_fix(REWORDED, label="Reword the line"))])

    spots = _spots(state, ideas)

    assert len(spots) == 1
    (fix,) = _offered(spots[0])
    assert fix.label == "Reword the line"
    assert fix.fix_id and fix.patch.block is not None and fix.patch.block.text == REWORDED
    assert spots[0].chosen_fix_id is None and spots[0].chosen_by is None


def test_a_fix_that_resolves_an_open_issue_survives() -> None:
    state = _state(text=OVER_LONG)  # the uncuttable picture freezes 5 s under the long line
    assert _open_pairs(state, *_draft(state)) == {("hold_bounded", "b1")}

    spots = _spots(state, SpotIdeas(spots=[_spot_idea(_block_fix(FITTING))]))

    assert len(spots) == 1 and len(_offered(spots[0])) == 1


def test_a_speed_fix_is_judged_as_the_viewers_choice_not_the_agents() -> None:
    # The run allows no slow-part fixes, so the agent may not propose a speed change; the viewer may
    # still choose one, and save_edit rechecks it with source="user". Validation must judge the same way.
    state = _state(fix_options=FixOptions(pauses=True, filler=True, retakes=True, slow_parts=False))
    assert _open_pairs(state, *_draft(state)) == set()

    spots = _spots(state, SpotIdeas(spots=[_spot_idea(_entry_fix(action="speed", speed=1.03))]))

    assert len(spots) == 1 and len(_offered(spots[0])) == 1


def test_a_spot_keeps_only_the_fixes_that_pass_validation_in_order() -> None:
    state = _state()
    ideas = SpotIdeas(
        spots=[
            _spot_idea(
                _block_fix(OVER_LONG, label="Keep the warning"),
                _entry_fix(action="speed", speed=2.0),
                _block_fix(REWORDED, label="Reword the line"),
            )
        ]
    )

    spots = _spots(state, ideas)

    assert len(spots) == 1
    assert [fix.label for fix in spots[0].fixes] == ["Speed this part up", "Reword the line", "Keep as is"]


def test_a_fix_with_only_a_soft_failure_stays_offered() -> None:
    # C6: dropping a key term is a soft finding: advice in review, never a reason to reject a fix.
    state = _state(transcript_ctx=TranscriptContext(steps=[], key_terms=["alpha"], drops=[]))
    without_term = FITTING.removeprefix("alpha ") + " upsilon phi"  # 20 words, inside the band
    script, plan = _with_patch(state, _block_fix(without_term).patch)
    key_terms = next(check for check in _rechecked(state, script, plan) if check.name == "key_terms_kept")
    assert key_terms.passed is False

    spots = _spots(state, SpotIdeas(spots=[_spot_idea(_block_fix(without_term))]))

    assert len(spots) == 1 and len(_offered(spots[0])) == 1


def test_a_spot_without_a_keep_choice_gets_one_last_and_marked_as_code() -> None:
    state = _state()
    (spot,) = _spots(state, SpotIdeas(spots=[_spot_idea(_entry_fix("speed", 1.5))]))
    assert [(fix.label, fix.by, fix.patch.keeps) for fix in spot.fixes] == [
        ("Speed this part up", "agent", False),
        ("Keep as is", "code", True),
    ]


def test_the_agents_own_keep_choice_stays_where_it_put_it_and_is_not_doubled() -> None:
    state = _state()
    ideas = SpotIdeas(spots=[_spot_idea(_keep(), _entry_fix("speed", 1.5), _keep("Keep it"))])
    (spot,) = _spots(state, ideas)
    assert [(fix.label, fix.by) for fix in spot.fixes] == [
        ("Leave it", "agent"),
        ("Speed this part up", "agent"),
    ]


def test_a_spot_whose_only_choice_is_keep_is_dropped() -> None:
    assert _spots(_state(), SpotIdeas(spots=[_spot_idea(_keep(), _block_fix(OVER_LONG))])) == []


def test_keep_as_is_changes_nothing() -> None:
    state = _state()
    assert _with_patch(state, FixPatch()) == _draft(state)
    keep = Fix(fix_id="k", label="Keep as is", patch=FixPatch(), by="code")
    assert review._patched(*_draft(state), keep) == _draft(state)


def test_a_patch_with_two_targets_is_still_refused() -> None:
    with pytest.raises(ValidationError, match="at most one target"):
        FixPatch(entry=EDLEntryPatch(seg_id="s1", action="keep"), block=BlockPatch(block_id="b1", text="x"))
