"""Applied-change projection and agent-copy checks; no database required."""

import json
from pathlib import Path

from app.contracts.pipeline import Proposal
from app.runs.changes import changes

_FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "proposal.json"


def _proposal() -> Proposal:
    return Proposal.model_validate(json.loads(_FIXTURE.read_text()))


def test_changes_cover_each_kind_and_detect_an_undo() -> None:
    agent = _proposal()
    entries = {entry.seg_id: entry for entry in agent.edit_plan.entries}
    entries["seg_01"] = entries["seg_01"].model_copy(update={"action": "cut"})
    entries["seg_03"] = entries["seg_03"].model_copy(update={"action": "speed", "speed": 1.5})
    entries["seg_05"] = entries["seg_05"].model_copy(update={"action": "cut"})
    agent = agent.model_copy(
        update={"edit_plan": agent.edit_plan.model_copy(update={"entries": list(entries.values())})}
    )

    latest = agent.model_copy(
        update={
            "edit_plan": agent.edit_plan.model_copy(
                update={
                    "entries": [
                        entry.model_copy(update={"action": "keep"}) if entry.seg_id == "seg_02" else entry
                        for entry in agent.edit_plan.entries
                    ]
                }
            )
        }
    )

    result = changes(agent, latest)
    assert {item.kind for item in result} == {"pause", "filler", "retake", "cut", "speed"}
    assert len(result) == 5
    assert {item.kind: item.reason for item in result}["filler"] == agent.transcript_ctx.drops[0].reason
    assert {item.kind: item.undone for item in result}["pause"] is True
    assert {item.kind: item.speed for item in result}["speed"] == 1.5


def test_drop_without_an_overlapping_cut_does_not_make_a_change() -> None:
    proposal = _proposal()

    result = changes(proposal, proposal)

    assert all(item.kind != "filler" for item in result)


def test_change_reason_with_an_internal_id_falls_back_to_plain_copy() -> None:
    agent = _proposal()
    entries = [
        entry.model_copy(update={"action": "speed", "speed": 1.5, "reasoning": "seg_05 is slow"})
        if entry.seg_id == "seg_05"
        else entry
        for entry in agent.edit_plan.entries
    ]
    agent = agent.model_copy(update={"edit_plan": agent.edit_plan.model_copy(update={"entries": entries})})

    reason = {item.change_id: item.reason for item in changes(agent, agent)}["seg_05"]

    assert reason == "A slow part was sped up."
