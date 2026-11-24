"""Pure projection of the latest version's edits, who made each one, and the agent's undone ones."""

from app.contracts.pipeline import Change, ChangeKind, EDLEntry, Proposal, ProposalOrigin
from app.runs.checks import plain_copy

_FALLBACK = {
    "pause": "A long pause was removed.",
    "filler": "A filler word was removed.",
    "retake": "A retake was removed.",
    "cut": "This part was cut.",
    "speed": "A slow part was sped up.",
}


def _origin(version: Proposal) -> ProposalOrigin:
    return version.origin or ("agent" if version.version == 1 else "edit")


def _kind(entry: EDLEntry, proposal: Proposal) -> tuple[ChangeKind, str]:
    """The change kind and its plain reason, from the version the entry belongs to."""
    overlapping_drop = next(
        (
            drop
            for drop in proposal.transcript_ctx.drops
            if max(entry.src[0], drop.span[0]) < min(entry.src[1], drop.span[1])
        ),
        None,
    )
    context = next((c for c in proposal.seg_contexts if c.seg_id == entry.seg_id), None)
    kind: ChangeKind
    if entry.action == "speed":
        kind = "speed"
    elif overlapping_drop is not None and overlapping_drop.kind == "filler":
        kind = "filler"
    elif overlapping_drop is not None and overlapping_drop.kind in ("false_start", "retake"):
        kind = "retake"
    elif context is not None and context.by == "code":
        kind = "pause"
    else:
        kind = "cut"
    reason = plain_copy(
        overlapping_drop.reason if overlapping_drop is not None else entry.reasoning, _FALLBACK[kind]
    )
    return kind, reason


def changes(*versions: Proposal) -> list[Change]:
    """Every cut or speed-up in the latest version, plus the agent's v1 ones it set back to keep.

    ``versions`` run oldest first: the agent's v1, any in between, the latest last. Each change is
    tagged with the origin of the earliest version that has it (same segment, span, action, speed).
    """
    agent_v1, latest = versions[0], versions[-1]

    def key(entry: EDLEntry) -> tuple[str, float, float]:
        return (entry.seg_id, entry.src[0], entry.src[1])

    def made_by(entry: EDLEntry) -> ProposalOrigin:
        wanted = (key(entry), entry.action, entry.speed)
        return next(
            _origin(version)
            for version in versions
            if any((key(e), e.action, e.speed) == wanted for e in version.edit_plan.entries)
        )

    listed: list[tuple[EDLEntry, Proposal, bool]] = [
        (entry, latest, False) for entry in latest.edit_plan.entries if entry.action != "keep"
    ]
    now = {key(entry) for entry, _, _ in listed}
    listed += [
        (entry, agent_v1, True)
        for entry in agent_v1.edit_plan.entries
        if entry.action != "keep" and key(entry) not in now
    ]
    listed.sort(key=lambda item: item[0].src[0])
    seen: set[str] = set()
    result: list[Change] = []
    for entry, owner, undone in listed:
        kind, reason = _kind(entry, owner)
        # one segment can hold several cuts: the first keeps the bare seg_id, later ones add their start
        change_id = entry.seg_id if entry.seg_id not in seen else f"{entry.seg_id}@{entry.src[0]:g}"
        seen.add(entry.seg_id)
        result.append(
            Change(
                change_id=change_id,
                kind=kind,
                span=entry.src,
                speed=entry.speed if kind == "speed" else None,
                reason=reason,
                undone=undone,
                origin="agent" if undone else made_by(entry),
            )
        )
    return result
