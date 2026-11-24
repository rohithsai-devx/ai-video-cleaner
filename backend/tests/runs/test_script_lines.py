"""Pure AI voice script-line projection."""

import json
from pathlib import Path

import pytest

from app.contracts.pipeline import (
    EditPlan,
    EDLEntry,
    Proposal,
    Script,
    ScriptBlock,
    SegContext,
    TranscriptContext,
)
from app.runs.script_lines import script_lines

_FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "proposal.json"


def _proposal() -> Proposal:
    return Proposal.model_validate(json.loads(_FIXTURE.read_text()))


def test_ai_lines_start_on_first_kept_segment_and_report_overflow() -> None:
    proposal = _proposal()
    first = proposal.script.blocks[0].model_copy(update={"est_dur": 15.0})
    proposal = proposal.model_copy(
        update={"script": proposal.script.model_copy(update={"blocks": [first, *proposal.script.blocks[1:]]})}
    )

    [line, *_] = script_lines(proposal, voice="ai", segments=[])

    assert line.block_id == "b1"
    assert line.start == 0.0
    assert line.end == 15.0
    # 12.4 s of picture slows to 0.85x (14.59 s); only the rest is held (D3), so overflow is the hold.
    assert line.overflow_s == pytest.approx(15.0 - 12.4 / 0.85)


def test_original_voice_has_no_script_lines() -> None:
    assert script_lines(_proposal(), voice="original", segments=[]) == []


def test_a_measured_clip_replaces_the_word_count_on_the_review_line() -> None:
    block = ScriptBlock(
        block_id="b1",
        text="one two three four",
        seg_ids=["s1"],
        source_span=(0.0, 4.0),
        target_min=2.0,
        target_max=2.0,
        est_dur=2.0,
    )
    proposal = Proposal(
        run_id="7c1f0a52-3d4e-4b8a-9f61-2e5d8a6b1c20",
        version=1,
        source="agent",
        script=Script(blocks=[block]),
        edit_plan=EditPlan(
            entries=[
                EDLEntry(
                    seg_id="s1", src=(0.0, 4.0), action="keep", speed=1.0, block_id="b1", reasoning="kept"
                )
            ]
        ),
        seg_contexts=[
            SegContext(
                seg_id="s1",
                label="screen",
                reasoning="visible",
                cuttable=False,
                min_dur=4.0,
                max_dur=4.0,
                max_speed=2.0,
                by="code",
            )
        ],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[],
        flags=[],
    )
    [estimated] = script_lines(proposal, voice="ai", segments=[])
    assert estimated.start == 0.0
    assert estimated.end == 2.0
    [measured] = script_lines(proposal, voice="ai", clip_seconds={"b1": 0.5}, segments=[])
    assert measured.start == 0.0
    assert measured.end == 0.5
    assert measured.overflow_s == 0.0


def test_a_later_cut_on_the_same_scene_reports_the_keep() -> None:
    # Keep (0, 2) then cut (2, 4) on s1. The line is the keep: start 0, no overflow on a 2 s line.
    block = ScriptBlock(
        block_id="b1",
        text="alpha beta",
        seg_ids=["s1"],
        source_span=(0.0, 4.0),
        target_min=1.0,
        target_max=2.0,
        est_dur=2.0,
    )
    proposal = Proposal(
        run_id="7c1f0a52-3d4e-4b8a-9f61-2e5d8a6b1c20",
        version=1,
        source="agent",
        script=Script(blocks=[block]),
        edit_plan=EditPlan(
            entries=[
                EDLEntry(
                    seg_id="s1", src=(0.0, 2.0), action="keep", speed=1.0, block_id="b1", reasoning="kept"
                ),
                EDLEntry(
                    seg_id="s1", src=(2.0, 4.0), action="cut", speed=1.0, block_id="b1", reasoning="cut"
                ),
            ]
        ),
        seg_contexts=[
            SegContext(
                seg_id="s1",
                label="screen",
                reasoning="visible",
                cuttable=True,
                min_dur=0.3,
                max_dur=4.0,
                max_speed=2.0,
                by="code",
            )
        ],
        transcript_ctx=TranscriptContext(steps=[], key_terms=[], drops=[]),
        checks=[],
        flags=[],
    )
    [line] = script_lines(proposal, voice="ai", segments=[])
    assert line.block_id == "b1"
    assert line.text == "alpha beta"
    assert line.start == 0.0
    assert line.end == 2.0
    assert line.overflow_s == 0.0
