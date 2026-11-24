"""Pure projection of AI narration against the picture time the fitter keeps for each block."""

from collections.abc import Mapping, Sequence

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import Proposal, ScriptLine, Segment
from app.runs.checks import segment_bounds
from app.runs.timeline import narrated_units


def script_lines(
    proposal: Proposal,
    *,
    voice: VoiceMode,
    segments: Sequence[Segment],
    clip_seconds: Mapping[str, float] | None = None,
) -> list[ScriptLine]:
    if voice != "ai":
        return []

    clips = {block.block_id: block.est_dur for block in proposal.script.blocks} | dict(clip_seconds or {})
    units = narrated_units(
        proposal.edit_plan.entries,
        proposal.seg_contexts,
        clips,
        0,
        bounds=segment_bounds(segments),
        drops=proposal.transcript_ctx.drops,
    )
    picture: dict[str, float] = {}
    for unit in units:
        if unit.block_id is None:
            continue
        moving = sum((piece.src[1] - piece.src[0]) / piece.speed for piece in unit.pieces if piece.speed > 0)
        picture[unit.block_id] = picture.get(unit.block_id, 0.0) + moving
    kept_start: dict[str, float] = {}
    for entry in sorted(proposal.edit_plan.entries, key=lambda entry: entry.src[0]):
        if entry.action == "cut" or entry.block_id is None or entry.block_id in kept_start:
            continue
        kept_start[entry.block_id] = entry.src[0]
    lines: list[ScriptLine] = []
    for block in proposal.script.blocks:
        start = kept_start.get(block.block_id, block.source_span[0])
        narration = clips[block.block_id]
        lines.append(
            ScriptLine(
                block_id=block.block_id,
                text=block.text,
                start=start,
                end=start + narration,
                overflow_s=max(0.0, narration - picture.get(block.block_id, 0.0)),
            )
        )
    return lines
