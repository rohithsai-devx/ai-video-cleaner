"""Pure projection of AI narration against the picture time the fitter keeps for each block."""

from collections.abc import Mapping, Sequence

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import Proposal, ScriptLine, Segment
from app.runs.checks import segment_bounds
from app.runs.timeline import narrate


def script_lines(
    proposal: Proposal,
    *,
    voice: VoiceMode,
    segments: Sequence[Segment],
    clip_seconds: Mapping[str, float] | None = None,
) -> list[ScriptLine]:
    if voice != "ai":
        return []

    # The same units render and preview play: an anchored block's lines each over their own stretch.
    clips, units = narrate(
        proposal.script,
        proposal.edit_plan.entries,
        proposal.seg_contexts,
        clip_seconds,
        0,
        bounds=segment_bounds(segments),
        drops=proposal.transcript_ctx.drops,
    )
    picture: dict[str, float] = {}
    spoken: dict[str, float] = {}  # anchored blocks: each line's lead-in and clip, summed
    held: dict[str, float] = {}
    for unit in units:
        if unit.block_id is None:
            continue
        moving = sum((piece.src[1] - piece.src[0]) / piece.speed for piece in unit.pieces if piece.speed > 0)
        picture[unit.block_id] = picture.get(unit.block_id, 0.0) + moving
        if unit.line is not None and unit.audio_key is not None:
            spoken[unit.block_id] = spoken.get(unit.block_id, 0.0) + unit.audio_offset + clips[unit.audio_key]
            held[unit.block_id] = held.get(unit.block_id, 0.0) + sum(p.freeze_s for p in unit.pieces)
    kept_start: dict[str, float] = {}
    for entry in sorted(proposal.edit_plan.entries, key=lambda entry: entry.src[0]):
        if entry.action == "cut" or entry.block_id is None or entry.block_id in kept_start:
            continue
        kept_start[entry.block_id] = entry.src[0]
    lines: list[ScriptLine] = []
    for block in proposal.script.blocks:
        start = kept_start.get(block.block_id, block.source_span[0])
        if block.block_id in spoken:
            narration = spoken[block.block_id]
            overflow = held[block.block_id]  # a line only overflows into its own stretch's hold
        else:
            narration = clips[block.block_id]
            overflow = max(0.0, narration - picture.get(block.block_id, 0.0))
        lines.append(
            ScriptLine(
                block_id=block.block_id,
                text=block.text,
                start=start,
                end=start + narration,
                overflow_s=overflow,
            )
        )
    return lines
