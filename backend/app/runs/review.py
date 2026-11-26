"""Proposal versions, user edits and approval.

Review lives outside the agent graph. The caller locks the run first.
"""

import hashlib
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import (
    CheckResult,
    EditPlan,
    EDLEntryPatch,
    Fix,
    FixOptions,
    Issue,
    Proposal,
    ProposalOrigin,
    Script,
    SegContext,
    Segment,
    Spot,
    TranscriptContext,
    Word,
)
from app.runs import voice_clips
from app.runs.anchoring import retext, with_lines_of
from app.runs.checks import (
    REVIEWER_CHECK,
    SOFT_CHECKS,
    VOICE_WPS,
    estimate_script,
    matching_clips,
    recheck,
)
from app.runs.exceptions import EditNotAllowed as EditNotAllowed
from app.runs.exceptions import InvalidEdl as InvalidEdl
from app.runs.exceptions import NoProposal as NoProposal
from app.runs.exceptions import NotReviewable as NotReviewable
from app.runs.exceptions import VersionConflict as VersionConflict
from app.runs.lifecycle import FIX_WAITING, Event, RunRef, advance, load
from app.runs.needs_you import issues_of as issues_of
from app.runs.needs_you import rekeyed as _rekeyed
from app.runs.needs_you import reviewer_issue_id as reviewer_issue_id
from app.runs.schemas import PreviewPiece, PreviewUnit, ProposalUpdate
from app.runs.timeline import plan_render
from app.shared.db import Conn, enqueue
from app.shared.storage import GcsStorage

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Keyframe:
    frame_id: str
    t: float
    uri: str  # gs:// URI; only signed URLs leave the server


def _to_proposal(row: dict[str, Any]) -> Proposal:
    checks = _rekeyed([CheckResult.model_validate(c) for c in row["checks"]])
    return Proposal(
        run_id=str(row["run_id"]),
        version=row["version"],
        source=row["source"],
        origin=row.get("origin"),
        script=Script.model_validate(row["script"]),
        edit_plan=EditPlan.model_validate(row["edit_plan"]),
        seg_contexts=[SegContext.model_validate(s) for s in row["seg_contexts"]],
        transcript_ctx=TranscriptContext.model_validate(row["transcript_ctx"]),
        checks=checks,
        flags=list(row["flags"] or []),
        spots=[Spot.model_validate(s) for s in (row.get("spots") or [])],
        issues=issues_of(checks),
    )


async def latest(conn: Conn, run: RunRef) -> tuple[UUID, Proposal] | None:
    cur = await conn.execute(
        "select p.*, r.flags from proposals p join runs r on r.id = p.run_id"
        " where p.run_id = %s order by p.version desc limit 1",
        (run.id,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return row["id"], _to_proposal(row)


async def versions(conn: Conn, run_id: UUID) -> list[Proposal]:
    """Every saved version, oldest first (the agent's v1 first); empty when there is none."""
    cur = await conn.execute(
        "select p.*, r.flags from proposals p join runs r on r.id = p.run_id"
        " where p.run_id = %s order by p.version",
        (run_id,),
    )
    return [_to_proposal(row) for row in await cur.fetchall()]


async def chosen_fixes(conn: Conn, run_id: UUID, *, up_to: int | None = None) -> dict[str, tuple[str, str]]:
    """The latest answer per spot (fix_id, by), as of version ``up_to`` when given; a null fix_id clears."""
    cur = await conn.execute(
        "select distinct on (e.target_id) e.target_id, e.user_value"
        " from review_edits e join proposals p on p.id = e.proposal_id"
        " where p.run_id = %s and e.kind = 'fix_chosen' and (%s::int is null or p.version <= %s)"
        " order by e.target_id, p.version desc, e.id desc",
        (run_id, up_to, up_to),
    )
    rows = await cur.fetchall()
    return {
        str(row["target_id"]): (str(row["user_value"]["fix_id"]), str(row["user_value"].get("by", "user")))
        for row in rows
        if row["user_value"] and row["user_value"].get("fix_id")
    }


async def voice_mode(conn: Conn, run_id: UUID) -> VoiceMode | None:
    cur = await conn.execute("select voice from runs where id = %s", (run_id,))
    row = await cur.fetchone()
    return None if row is None else row["voice"]


@dataclass(frozen=True)
class VoiceSettings:
    """What the preview needs from the run row: voice mode, chosen voice, mezzanine fps, segments."""

    voice: VoiceMode
    voice_id: str | None
    fps: float
    segments: tuple[Segment, ...]


async def voice_settings(conn: Conn, run_id: UUID) -> VoiceSettings | None:
    cur = await conn.execute("select voice, voice_id, pre from runs where id = %s", (run_id,))
    row = await cur.fetchone()
    if row is None:
        return None
    pre = row["pre"] or {}
    fps = float(pre.get("fps") or 30.0)
    segments = tuple(Segment.model_validate(s) for s in pre.get("segments") or [])
    return VoiceSettings(voice=row["voice"], voice_id=row["voice_id"], fps=fps, segments=segments)


def preview_units(
    proposal: Proposal,
    *,
    voice: VoiceMode,
    fps: float,
    segments: Sequence[Segment],
    clip_seconds: dict[str, float],
) -> list[PreviewUnit]:
    """plan_render for this version, as the API shape. Measured clip lengths where they exist."""
    proposal = proposal.model_copy(update={"script": estimate_script(proposal.script)})
    return [
        PreviewUnit(
            pieces=[PreviewPiece(src=p.src, speed=p.speed, freeze_s=p.freeze_s) for p in unit.pieces],
            audio=unit.audio,
            block_id=unit.block_id,
            seconds=unit.seconds,
            clip_key=unit.audio_key if unit.audio == "clip" else None,
            audio_offset=unit.audio_offset,
        )
        for unit in plan_render(proposal, voice=voice, fps=fps, segments=segments, clip_seconds=clip_seconds)
    ]


async def enqueue_voice(conn: Conn, run: RunRef, version: int) -> None:
    """Outbox row for the review clips of ``version``; written in the transaction that saved it."""
    await enqueue(
        conn,
        workspace_id=run.workspace_id,
        run_id=run.id,
        queue="post-io",
        stage=f"voice:v{version}",
        attempt=run.attempt,
        payload={"run_id": str(run.id), "stage": "voice", "version": version, "attempt": run.attempt},
    )


async def peaks_uri(conn: Conn, run_id: UUID) -> str | None:
    cur = await conn.execute("select pre from runs where id = %s", (run_id,))
    row = await cur.fetchone()
    return ((row or {}).get("pre") or {}).get("peaks_uri")


async def keyframes(conn: Conn, run: RunRef) -> list[Keyframe]:
    cur = await conn.execute("select pre from runs where id = %s", (run.id,))
    row = await cur.fetchone()
    pre = (row or {}).get("pre") or {}
    return [
        Keyframe(frame_id=k["frame_id"], t=float(k["t"]), uri=k["uri"])
        for k in pre.get("keyframes", [])
        if k.get("uri")
    ]


async def read(conn: Conn, run_id: UUID) -> tuple[Proposal, list[Keyframe]] | None:
    """Latest proposal and its keyframes. None if the run is invisible; NoProposal if it has none yet."""
    run = await load(conn, run_id, for_update=False)
    if run is None:
        return None
    found = await latest(conn, run)
    if found is None:
        raise NoProposal("run has no proposal yet")
    return found[1], await keyframes(conn, run)


def _keyed_diff[T: BaseModel](
    path: str, old: list[T], new: list[T], key: Callable[[T], str], editable: set[str]
) -> list[str]:
    """Same keys, and only ``editable`` fields may differ. Returns the offending field paths."""
    old_by = {key(x): x for x in old}
    new_by = {key(x): x for x in new}
    if len(old_by) != len(old) or len(new_by) != len(new) or old_by.keys() != new_by.keys():
        return [f"{path} ids"]
    bad: list[str] = []
    for k, n in new_by.items():
        before = old_by[k].model_dump(mode="json", exclude=editable)
        after = n.model_dump(mode="json", exclude=editable)
        bad.extend(f"{path}[{k}].{f}" for f in before if before[f] != after[f])
    return bad


def _check_trust(old: Proposal, new: ProposalUpdate) -> None:
    """A user may change only script block text, EDL action/speed and must_keep; ids must match."""
    # Estimates are derived again after validation, so a stale client estimate is harmless.
    bad = _keyed_diff(
        "script.blocks",
        old.script.blocks,
        new.script.blocks,
        lambda b: b.block_id,
        {"text", "est_dur", "lines"},
    )
    # A scene can have several cuts; immutable entry fields identify each position.
    if len(old.edit_plan.entries) != len(new.edit_plan.entries):
        bad.append("edit_plan.entries ids")
    else:
        for index, (previous, entry) in enumerate(
            zip(old.edit_plan.entries, new.edit_plan.entries, strict=True)
        ):
            before = previous.model_dump(mode="json", exclude={"action", "speed"})
            after = entry.model_dump(mode="json", exclude={"action", "speed"})
            bad.extend(
                f"edit_plan.entries[{index}].{field}" for field in before if before[field] != after[field]
            )
    bad += _keyed_diff("seg_contexts", old.seg_contexts, new.seg_contexts, lambda s: s.seg_id, {"must_keep"})
    if old.script.model_dump(mode="json", exclude={"blocks"}) != new.script.model_dump(
        mode="json", exclude={"blocks"}
    ):
        bad.append("script")
    if old.edit_plan.model_dump(mode="json", exclude={"entries"}) != new.edit_plan.model_dump(
        mode="json", exclude={"entries"}
    ):
        bad.append("edit_plan")
    if bad:
        raise EditNotAllowed("edit changes fields outside the trust rule: " + ", ".join(bad))


def _review_edits(old: Proposal, new: ProposalUpdate) -> list[tuple[str, str, Any, Any]]:
    """(kind, target_id, agent_value, user_value) for each change, against the previous version."""
    edits: list[tuple[str, str, Any, Any]] = []
    old_blocks = {b.block_id: b.text for b in old.script.blocks}
    for b in new.script.blocks:
        if old_blocks.get(b.block_id) != b.text:
            edits.append(("block_text", b.block_id, old_blocks.get(b.block_id), b.text))
    for prev, e in zip(old.edit_plan.entries, new.edit_plan.entries, strict=True):
        if (prev.action == "cut") != (e.action == "cut"):
            edits.append(("cut_toggle", e.seg_id, prev.action, e.action))
        if prev.speed != e.speed:
            edits.append(("speed", e.seg_id, prev.speed, e.speed))
    old_keep = {s.seg_id: s.must_keep for s in old.seg_contexts}
    for s in new.seg_contexts:
        if old_keep.get(s.seg_id) != s.must_keep:
            edits.append(("must_keep", s.seg_id, old_keep.get(s.seg_id), s.must_keep))
    spots = {spot.spot_id: spot for spot in old.spots}
    for spot_id, fix_id in new.chosen_fixes.items():
        spot = spots.get(spot_id)
        if spot is None or fix_id not in {fix.fix_id for fix in spot.fixes}:
            raise EditNotAllowed("chosen_fixes contains an unknown spot or fix")
        edits.append(("fix_chosen", spot_id, None, {"fix_id": fix_id, "by": "user"}))
    return edits


def _stored_spots(spots: list[Spot]) -> list[Spot]:
    return [
        spot.model_copy(update={"chosen_fix_id": None, "chosen_by": None, "default_fix_id": None})
        for spot in spots
    ]


async def _write_fix_choices(
    conn: Conn,
    run: RunRef,
    proposal_id: UUID,
    choices: list[tuple[str, str | None, str]],
) -> None:
    """(spot_id, fix_id, by) answers on this version; a null fix_id clears the spot's answer."""
    if not choices:
        return
    async with conn.cursor() as cur:
        await cur.executemany(
            "insert into review_edits (workspace_id, proposal_id, user_id, kind, target_id,"
            " agent_value, user_value) values (%s, %s, app.uid(), 'fix_chosen', %s, null, %s)",
            [
                (run.workspace_id, proposal_id, spot_id, Jsonb({"fix_id": fix_id, "by": by}))
                for spot_id, fix_id, by in choices
            ],
        )


async def _check_inputs(conn: Conn, run: RunRef) -> tuple[VoiceMode, FixOptions, list[Word], list[Segment]]:
    """Voice, fix options and preprocess data the mechanical checks read."""
    cur = await conn.execute("select voice, fix_options, pre from runs where id = %s", (run.id,))
    row = await cur.fetchone()
    assert row is not None
    pre = row["pre"] or {}
    voice: VoiceMode = row["voice"]
    return (
        voice,
        FixOptions.model_validate(row["fix_options"] or {}),
        [Word.model_validate(w) for w in pre.get("words") or []],
        [Segment.model_validate(s) for s in pre.get("segments") or []],
    )


async def _measured(
    storage: GcsStorage | None, conn: Conn, run: RunRef, proposal: Proposal, voice: VoiceMode
) -> dict[str, float] | None:
    """Stored clip lengths for this script. None when this check has no storage or no AI voice."""
    if storage is None or voice != "ai":
        return None
    cur = await conn.execute("select voice_id from runs where id = %s", (run.id,))
    row = await cur.fetchone()
    voice_id = None if row is None else row["voice_id"]
    found = await voice_clips.existing_clips(storage, run.id, proposal, voice_clips.resolve_voice(voice_id))
    return {block_id: ref.duration_s for block_id, ref in found.items() if ref is not None}


def _check_base(base_version: int | None, latest_: Proposal) -> None:
    """Compare-and-set on the version. Safe without a race window: the caller holds the run row lock."""
    if base_version is not None and base_version != latest_.version:
        raise VersionConflict(base_version, latest_.version)


async def save_edit(
    conn: Conn, run: RunRef, update: ProposalUpdate, *, storage: GcsStorage | None = None
) -> Proposal:
    """Write version n+1 (source='user') after the trust rule passes. The run must be locked."""
    if run.status != "awaiting_review":
        raise NotReviewable(f"run is {run.status}, not awaiting_review")
    found = await latest(conn, run)
    if found is None:
        raise NoProposal("run has no proposal yet")
    _, old = found
    _check_base(update.base_version, old)
    _check_trust(old, update)
    # Lines come from the saved version, re-split for the new text (a client's lines are not trusted).
    update = update.model_copy(update={"script": estimate_script(with_lines_of(old.script, update.script))})
    voice, fix_options, words, segments = await _check_inputs(conn, run)
    draft = old.model_copy(update={"script": update.script, "edit_plan": update.edit_plan})
    checks = recheck(
        update.script,
        update.edit_plan,
        update.seg_contexts,
        old.transcript_ctx,
        words,
        segments,
        run.duration_s,
        voice,
        VOICE_WPS,
        fix_options,
        "user",
        for_review=True,
        clip_seconds=await _measured(storage, conn, run, draft, voice),
    )
    # Reviewer issues are advisory: one whose block or entry the user edited is cleared, not re-judged.
    checks += _untouched_reviewer(old, update.script, update.edit_plan)
    new = old.model_copy(
        update={
            "version": old.version + 1,  # safe: the run row is locked
            "source": "user",
            "origin": "edit",
            "script": update.script,
            "edit_plan": update.edit_plan,
            "seg_contexts": update.seg_contexts,
            "spots": _stored_spots(old.spots),
            "checks": checks,
            "issues": issues_of(checks),
        }
    )
    cur = await conn.execute(
        "insert into proposals (workspace_id, run_id, version, source, origin, script, edit_plan,"
        " seg_contexts, transcript_ctx, checks, spots)"
        " values (%s, %s, %s, 'user', 'edit', %s, %s, %s, %s, %s, %s)"
        " returning id",
        (
            run.workspace_id,
            run.id,
            new.version,
            Jsonb(update.script.model_dump(mode="json")),
            Jsonb(update.edit_plan.model_dump(mode="json")),
            Jsonb([s.model_dump(mode="json") for s in update.seg_contexts]),
            Jsonb(old.transcript_ctx.model_dump(mode="json")),
            Jsonb([c.model_dump(mode="json") for c in checks]),
            Jsonb([spot.model_dump(mode="json") for spot in new.spots]),
        ),
    )
    row = await cur.fetchone()
    assert row is not None
    edits = _review_edits(old, update)
    if edits:
        async with conn.cursor() as c:
            await c.executemany(
                "insert into review_edits (workspace_id, proposal_id, user_id, kind, target_id,"
                " agent_value, user_value) values (%s, %s, app.uid(), %s, %s, %s, %s)",
                [(run.workspace_id, row["id"], k, t, Jsonb(a), Jsonb(u)) for k, t, a, u in edits],
            )
    if voice == "ai":
        await enqueue_voice(conn, run, new.version)
    return new


async def restore_version(
    conn: Conn, run: RunRef, base_version: int, version: int, *, storage: GcsStorage | None = None
) -> Proposal:
    """Undo for Fix with AI: write version n+1 (source='user') with an earlier version's content.

    The earlier version was a saved proposal, so the trust rule for hand edits does not apply; checks are
    recomputed as for any edit and its advisory reviewer issues come back with it. The run must be locked.
    """
    if run.status != "awaiting_review":
        raise NotReviewable(f"run is {run.status}, not awaiting_review")
    found = await latest(conn, run)
    if found is None:
        raise NoProposal("run has no proposal yet")
    _, current = found
    _check_base(base_version, current)
    cur = await conn.execute(
        "select p.*, r.flags from proposals p join runs r on r.id = p.run_id"
        " where p.run_id = %s and p.version = %s",
        (run.id, version),
    )
    row = await cur.fetchone()
    if row is None or version >= current.version:
        raise NoProposal(f"version {version} is not an earlier version of this run")
    old = _to_proposal(row)
    voice, fix_options, words, segments = await _check_inputs(conn, run)
    checks = recheck(
        old.script,
        old.edit_plan,
        old.seg_contexts,
        old.transcript_ctx,
        words,
        segments,
        run.duration_s,
        voice,
        VOICE_WPS,
        fix_options,
        "user",
        for_review=True,
        clip_seconds=await _measured(storage, conn, run, old, voice),
    )
    checks += [check for check in old.checks if check.name == REVIEWER_CHECK]
    new = old.model_copy(
        update={
            "version": current.version + 1,  # safe: the run row is locked
            "source": "user",
            "origin": "restore",
            "spots": _stored_spots(old.spots),
            "checks": checks,
            "issues": issues_of(checks),
        }
    )
    cur = await conn.execute(
        "insert into proposals (workspace_id, run_id, version, source, origin, script, edit_plan,"
        " seg_contexts, transcript_ctx, checks, spots)"
        " values (%s, %s, %s, 'user', 'restore', %s, %s, %s, %s, %s, %s) returning id",
        (
            run.workspace_id,
            run.id,
            new.version,
            Jsonb(new.script.model_dump(mode="json")),
            Jsonb(new.edit_plan.model_dump(mode="json")),
            Jsonb([item.model_dump(mode="json") for item in new.seg_contexts]),
            Jsonb(new.transcript_ctx.model_dump(mode="json")),
            Jsonb([item.model_dump(mode="json") for item in new.checks]),
            Jsonb([spot.model_dump(mode="json") for spot in new.spots]),
        ),
    )
    row = await cur.fetchone()
    assert row is not None
    # Each answer goes back to what it was at the restored version: one given later is cleared.
    then = await chosen_fixes(conn, run.id, up_to=version)
    now = await chosen_fixes(conn, run.id)
    await _write_fix_choices(
        conn,
        run,
        row["id"],
        [
            (spot.spot_id, then[spot.spot_id][0], then[spot.spot_id][1])
            if spot.spot_id in then
            else (spot.spot_id, None, "user")
            for spot in old.spots
            if then.get(spot.spot_id) != now.get(spot.spot_id)
        ],
    )
    if voice == "ai":
        await enqueue_voice(conn, run, new.version)
    return new


async def approve(
    conn: Conn, run: RunRef, base_version: int | None = None, *, storage: GcsStorage | None = None
) -> list[Event]:
    """Re-check the latest version, record the approval, advance to approved (enqueues post-io).

    With ``base_version``, the latest version must be that one. The run must be locked.
    """
    if run.status != "awaiting_review":
        raise NotReviewable(f"run is {run.status}, not awaiting_review")
    found = await latest(conn, run)
    if found is None:
        raise NoProposal("run has no proposal yet")
    pid, proposal = found
    _check_base(base_version, proposal)
    voice, fix_options, words, segments = await _check_inputs(conn, run)
    choices = await chosen_fixes(conn, run.id)
    open_spots = [spot for spot in proposal.spots if not _valid_choice(spot, choices.get(spot.spot_id))]
    script = proposal.script
    edit_plan = proposal.edit_plan
    defaults: list[tuple[str, str | None, str]] = []
    if open_spots:
        clips = await _measured(storage, conn, run, proposal, voice)
        picked = _pick_defaults(run, proposal, open_spots, voice, fix_options, words, segments, clips)
        if picked:
            script, edit_plan = _apply_default_fixes(proposal, picked)
            defaults = [(spot.spot_id, fix.fix_id, "default") for spot, fix in picked]
    checks = recheck(
        script,
        edit_plan,
        proposal.seg_contexts,
        proposal.transcript_ctx,
        words,
        segments,
        run.duration_s,
        voice,
        VOICE_WPS,
        fix_options,
        "user" if open_spots else proposal.source,
        for_review=True,
        clip_seconds=await _measured(
            storage, conn, run, proposal.model_copy(update={"script": script, "edit_plan": edit_plan}), voice
        ),
    )
    failed = [check for check in checks if not check.passed and check.name not in SOFT_CHECKS]
    if failed:
        raise InvalidEdl(failed[0], sum(len(check.issues) or 1 for check in failed))
    if open_spots:
        updated = proposal.model_copy(
            update={
                "version": proposal.version + 1,
                "source": "user",
                "origin": "approve",
                "script": script,
                "edit_plan": edit_plan,
                "spots": _stored_spots(proposal.spots),
                "checks": checks,
            }
        )
        cur = await conn.execute(
            "insert into proposals (workspace_id, run_id, version, source, origin, script, edit_plan,"
            " seg_contexts, transcript_ctx, checks, spots)"
            " values (%s, %s, %s, 'user', 'approve', %s, %s, %s, %s, %s, %s) returning id",
            (
                run.workspace_id,
                run.id,
                updated.version,
                Jsonb(updated.script.model_dump(mode="json")),
                Jsonb(updated.edit_plan.model_dump(mode="json")),
                Jsonb([item.model_dump(mode="json") for item in updated.seg_contexts]),
                Jsonb(updated.transcript_ctx.model_dump(mode="json")),
                Jsonb([item.model_dump(mode="json") for item in updated.checks]),
                Jsonb([spot.model_dump(mode="json") for spot in updated.spots]),
            ),
        )
        row = await cur.fetchone()
        assert row is not None
        pid = row["id"]
        await _write_fix_choices(conn, run, pid, defaults)
    await conn.execute(
        "update proposals set approved_by = app.uid(), approved_at = now() where id = %s", (pid,)
    )
    return await advance(conn, run, "approved", stage="approved")


def _pick_defaults(
    run: RunRef,
    proposal: Proposal,
    open_spots: list[Spot],
    voice: VoiceMode,
    fix_options: FixOptions,
    words: list[Word],
    segments: list[Segment],
    clips: dict[str, float] | None,
) -> list[tuple[Spot, Fix]]:
    """The fix approve applies to each open spot: the first that keeps the draft no worse.

    A spot saved before fixes were validated can offer a choice that no longer fits, and that must
    not block a render of the draft the user is looking at: the spot is left open instead.
    """

    def failing(
        candidate: tuple[Script, EditPlan], clip_seconds: dict[str, float] | None
    ) -> set[tuple[str, str]]:
        return _failing_pairs(
            *candidate,
            proposal.seg_contexts,
            proposal.transcript_ctx,
            words,
            segments,
            run.duration_s,
            voice,
            fix_options,
            clip_seconds=clip_seconds,
        )

    base_pairs = failing((proposal.script, proposal.edit_plan), clips)
    picked: list[tuple[Spot, Fix]] = []
    running: tuple[Script, EditPlan] = (proposal.script, proposal.edit_plan)
    for spot in open_spots:
        fix = next(
            (
                fix
                for fix in spot.fixes
                # "Keep as is" added by code is never a default: the agent did not choose it.
                if fix.by != "code"
                and not (
                    failing(
                        (candidate := _patched(*running, fix)),
                        matching_clips(proposal.script, candidate[0], clips),
                    )
                    - base_pairs
                )
            ),
            None,
        )
        if fix is None:
            log.warning("spot %s left open for run %s: no fix keeps the draft clean", spot.spot_id, run.id)
            continue
        picked.append((spot, fix))
        running = _apply_default_fixes(proposal, picked)
    return picked


async def default_fix_ids(
    conn: Conn,
    run_id: UUID,
    proposal: Proposal,
    choices: dict[str, tuple[str, str]],
    *,
    storage: GcsStorage | None = None,
) -> dict[str, str]:
    """spot_id -> the fix approve would choose for each open spot; a spot with none is absent."""
    open_spots = [spot for spot in proposal.spots if not _valid_choice(spot, choices.get(spot.spot_id))]
    if not open_spots:
        return {}
    run = await load(conn, run_id, for_update=False)
    if run is None:
        return {}
    voice, fix_options, words, segments = await _check_inputs(conn, run)
    clips = await _measured(storage, conn, run, proposal, voice)
    try:
        picked = _pick_defaults(run, proposal, open_spots, voice, fix_options, words, segments, clips)
    except ValueError:
        # A stored spot whose patch names a missing block or scene: approve reports it, but reading
        # the proposal must not fail. The dialog then says the AI leaves those parts as they are.
        return {}
    return {spot.spot_id: fix.fix_id for spot, fix in picked}


def _valid_choice(spot: Spot, choice: tuple[str, str] | None) -> bool:
    return choice is not None and choice[0] in {fix.fix_id for fix in spot.fixes}


def _patched(script: Script, plan: EditPlan, fix: Fix) -> tuple[Script, EditPlan]:
    """The draft a fix produces: the block text or the entry action and speed, in place."""
    patch = fix.patch
    if patch.keeps:
        return script, plan  # "Keep as is"
    if patch.block is not None:
        blocks = [
            retext(block, patch.block.text) if block.block_id == patch.block.block_id else block
            for block in script.blocks
        ]
        return script.model_copy(update={"blocks": blocks}), plan
    assert patch.entry is not None
    entries = [
        entry.model_copy(update={"action": patch.entry.action, "speed": patch.entry.speed})
        if entry.seg_id == patch.entry.seg_id
        else entry
        for entry in plan.entries
    ]
    return script, plan.model_copy(update={"entries": entries})


def _failing_pairs(
    script: Script,
    plan: EditPlan,
    seg_contexts: list[SegContext],
    transcript: TranscriptContext,
    words: list[Word],
    segments: list[Segment],
    duration_s: float | None,
    voice: VoiceMode,
    fix_options: FixOptions,
    clip_seconds: dict[str, float] | None = None,
) -> set[tuple[str, str]]:
    """Failing (check, where) pairs a saved version of this draft carries; advisory notes aside."""
    checks = recheck(
        script,
        plan,
        seg_contexts,
        transcript,
        words,
        segments,
        duration_s,
        voice,
        VOICE_WPS,
        fix_options,
        "user",
        for_review=True,
        clip_seconds=clip_seconds,
    )
    return _failed_items(checks)


def _apply_default_fixes(proposal: Proposal, picked: list[tuple[Spot, Fix]]) -> tuple[Script, EditPlan]:
    """The plan after each open spot's first fix is applied, as save-time version n+1 would store it.

    An entry patch names a ``seg_id`` and applies to every entry with that seg_id, in place: a
    scene split into several cut entries keeps all of them, in order (count and positions never
    change). That matches the reviewer's view, where a chosen fix patch reaches each entry with
    the same seg_id (``effectiveEntries`` in review-model.ts).
    """
    blocks = {block.block_id: block for block in proposal.script.blocks}
    known = {entry.seg_id for entry in proposal.edit_plan.entries}
    entry_patches: dict[str, EDLEntryPatch] = {}
    for _spot, fix in picked:
        patch = fix.patch
        if patch.block is not None:
            block = blocks.get(patch.block.block_id)
            if block is None:
                raise ValueError(f"default fix refers to unknown block {patch.block.block_id}")
            blocks[block.block_id] = retext(block, patch.block.text)
        elif patch.entry is not None:
            if patch.entry.seg_id not in known:
                raise ValueError(f"default fix refers to unknown segment {patch.entry.seg_id}")
            entry_patches[patch.entry.seg_id] = patch.entry
    entries = [
        entry.model_copy(update={"action": patch.action, "speed": patch.speed})
        if (patch := entry_patches.get(entry.seg_id)) is not None
        else entry
        for entry in proposal.edit_plan.entries
    ]
    return (
        estimate_script(proposal.script.model_copy(update={"blocks": list(blocks.values())})),
        proposal.edit_plan.model_copy(update={"entries": entries}),
    )


def _edited_ids(old: Proposal, script: Script, plan: EditPlan) -> set[str]:
    before = {block.block_id: block for block in old.script.blocks}
    ids = {block.block_id for block in script.blocks if before.get(block.block_id) != block}
    ids |= set(before) - {block.block_id for block in script.blocks}
    entries = {entry.seg_id: entry for entry in old.edit_plan.entries}
    ids |= {entry.seg_id for entry in plan.entries if entries.get(entry.seg_id) != entry}
    return ids


def _changed_targets(old: Proposal, script: Script, plan: EditPlan) -> set[str]:
    """The block and entry ids a fix really changed: text, action or speed, not derived durations.

    ``estimate_script`` rewrites ``est_dur`` on every block, so comparing whole models would call
    an untouched block edited and let a no-op fix through.
    """
    before = {block.block_id: block.text for block in old.script.blocks}
    ids = {block.block_id for block in script.blocks if before.get(block.block_id) != block.text}
    old_entries = {(e.seg_id, tuple(e.src)): (e.action, e.speed) for e in old.edit_plan.entries}
    ids |= {
        entry.seg_id
        for entry in plan.entries
        if old_entries.get((entry.seg_id, tuple(entry.src))) != (entry.action, entry.speed)
    }
    # a block or segment the draft removed changed too: nothing that pointed at it still holds
    ids |= set(before) - {block.block_id for block in script.blocks}
    ids |= {e.seg_id for e in old.edit_plan.entries} - {e.seg_id for e in plan.entries}
    return ids


def _spot_targets(spot: Spot) -> set[str]:
    """Every block or segment the spot's fixes patch."""
    return {
        target
        for fix in spot.fixes
        for target in (
            fix.patch.block.block_id if fix.patch.block is not None else None,
            fix.patch.entry.seg_id if fix.patch.entry is not None else None,
        )
        if target is not None
    }


def _untouched_reviewer(old: Proposal, script: Script, plan: EditPlan) -> list[CheckResult]:
    """The saved version's reviewer issues whose block or entry this draft does not touch."""
    edited = _edited_ids(old, script, plan)
    out: list[CheckResult] = []
    for check in old.checks:
        if check.name != REVIEWER_CHECK:
            continue
        kept = [issue for issue in check.issues if issue.where not in edited]
        if kept:
            out.append(check.model_copy(update={"issues": kept}))
    return out


async def draft_issues(
    conn: Conn,
    run: RunRef,
    old: Proposal,
    script: Script,
    edit_plan: EditPlan,
    seg_contexts: list[SegContext],
    *,
    storage: GcsStorage | None = None,
) -> list[Issue]:
    """The review issues a save of this draft would store: a dry run of ``save_edit``'s checks.

    Same inputs as save_edit (voice, fix options, words, segments, duration from the run), same
    carry-forward of the saved version's untouched reviewer issues, same ``issues_of`` dedupe, so
    a draft card's id matches the saved card after a save. Nothing is written.
    """
    script = estimate_script(with_lines_of(old.script, script))
    voice, fix_options, words, segments = await _check_inputs(conn, run)
    draft = old.model_copy(update={"script": script, "edit_plan": edit_plan, "seg_contexts": seg_contexts})
    checks = recheck(
        script,
        edit_plan,
        seg_contexts,
        old.transcript_ctx,
        words,
        segments,
        run.duration_s,
        voice,
        VOICE_WPS,
        fix_options,
        "user",
        for_review=True,
        clip_seconds=await _measured(storage, conn, run, draft, voice),
    )
    # Reviewer issues are advisory and carried forward exactly as a save would.
    checks += _untouched_reviewer(old, script, edit_plan)
    return issues_of(checks)


def fix_issues(base: Proposal, payload: dict[str, Any], duration: float) -> list[Issue]:
    """The chosen issues plus the instruction as a user issue."""
    wanted = set(payload.get("issue_ids") or [])
    instruction = (payload.get("instruction") or "").strip()
    # An instruction with no chosen cards is a whole-video request, judged by no new failures: it
    # does not take on every card that happens to be open.
    chosen = [issue for issue in base.issues if issue.issue_id in wanted]
    if instruction:
        raw_span = payload.get("span")
        scoped = chosen and len({issue.where for issue in chosen}) == 1
        span = (
            (float(raw_span[0]), float(raw_span[1]))
            if raw_span
            else (chosen[0].span if scoped else (0.0, duration))
        )
        chosen.append(
            Issue(
                issue_id="user-instruction",
                where=chosen[0].where if scoped else ("video" if not raw_span else "moment"),
                span=span,
                problem=instruction,
                fix=instruction,
                source="user",
                structural=not scoped or any(issue.structural for issue in chosen),
            )
        )
    return chosen


async def request_fix(
    conn: Conn,
    run: RunRef,
    *,
    base_version: int,
    issue_ids: list[str],
    instruction: str | None,
    span: tuple[float, float] | None,
) -> list[Event]:
    """awaiting_review -> fixing plus the outbox row for the worker, in the caller's transaction."""
    if run.status != "awaiting_review":
        raise NotReviewable(f"run is {run.status}, not awaiting_review")
    found = await latest(conn, run)
    if found is None:
        raise NoProposal("run has no proposal yet")
    _check_base(base_version, found[1])
    known = {issue.issue_id for issue in found[1].issues}
    if not (instruction or "").strip() and not (set(issue_ids) & known):
        raise EditNotAllowed("choose an issue or say what to change")
    events = await advance(conn, run, "fixing", stage=FIX_WAITING)
    request = uuid4().hex[:12]
    await enqueue(
        conn,
        workspace_id=run.workspace_id,
        run_id=run.id,
        queue="fix",
        # Each request gets its own id: a failed fix leaves the same base version, and a retry with the
        # same task id would be dropped by the outbox's unique task_id (the run would stay `fixing`).
        stage=f"fix:v{base_version}:{request}",
        attempt=run.attempt,
        payload={
            "run_id": str(run.id),
            "attempt": run.attempt,
            "stage": "fix",
            "base_version": base_version,
            "request": request,
            "issue_ids": [issue_id for issue_id in issue_ids if issue_id in known],
            "instruction": instruction,
            "span": list(span) if span else None,
        },
    )
    return events


class _FixOutput(BaseModel):
    script: Script
    edit_plan: EditPlan
    seg_contexts: list[SegContext]
    transcript_ctx: TranscriptContext
    checks: list[CheckResult]
    spots: list[Spot] = []


async def save_fix(
    conn: Conn,
    run: RunRef,
    base: Proposal,
    out: BaseModel,
    issues: list[Issue],
    *,
    storage: GcsStorage | None = None,
    origin: ProposalOrigin = "fix",
) -> Proposal | None:
    """Save the fix as version n+1 (source 'user') when it succeeded, else None (n stays current).

    Success: the chosen check issues are resolved and no check that passed on n now fails. Other
    issues that were already open may stay open. The run must be locked.
    """
    fixed = _FixOutput.model_validate(out.model_dump())
    fixed = fixed.model_copy(update={"script": estimate_script(fixed.script)})
    found = await latest(conn, run)
    if found is None or found[1].version != base.version:
        return None
    voice, fix_options, words, segments = await _check_inputs(conn, run)
    held = base.model_copy(
        update={"script": fixed.script, "edit_plan": fixed.edit_plan, "seg_contexts": fixed.seg_contexts}
    )
    checks = recheck(
        fixed.script,
        fixed.edit_plan,
        fixed.seg_contexts,
        fixed.transcript_ctx,
        words,
        segments,
        run.duration_s,
        voice,
        VOICE_WPS,
        fix_options,
        "user",
        for_review=True,
        clip_seconds=await _measured(storage, conn, run, held, voice),
    )
    before = _failed_items(base.checks)
    now_failing = _failed_items(checks)
    chosen = {(issue.check, issue.where) for issue in issues if issue.source == "check"}
    advisory = [check for check in fixed.checks if check.name == REVIEWER_CHECK]
    open_review = {issue.where for check in advisory for issue in check.issues}
    chosen_review = {issue.where for issue in issues if issue.source == "reviewer"}
    # An advisory note is a second opinion, not a gate: a fix lands when it actually changed that
    # target and broke no check, even if the reviewer still wants more. Otherwise a reworded block
    # can never be saved and the viewer is told nothing changed.
    edited = _changed_targets(base, fixed.script, fixed.edit_plan)
    still_flagged = chosen_review & open_review - edited
    if now_failing - before or chosen & now_failing or still_flagged:
        log.warning(
            "fix rejected for run %s: failed_checks=%s unresolved_reviewer_targets=%s",
            run.id,
            [(check.name, check.message) for check in checks if not check.passed],
            sorted(still_flagged),
        )
        return None
    # Reviewer notes: the base's stay for targets the fix left alone, the fix graph's count only for
    # targets it changed. A structural fix reworks the whole draft, so the base's whole-video notes go.
    structural = any(issue.structural for issue in issues)
    kept_review = [
        check.model_copy(
            update={
                "issues": [
                    issue
                    for issue in check.issues
                    if issue.where not in edited and not (structural and issue.where in ("draft", "video"))
                ]
            }
        )
        for check in base.checks
        if check.name == REVIEWER_CHECK
    ]
    new_review = [
        check.model_copy(update={"issues": [issue for issue in check.issues if issue.where in edited]})
        for check in advisory
    ]
    checks += _rekeyed([check for check in [*kept_review, *new_review] if check.issues])
    # Questions survive a fix: a base spot whose targets all still exist unchanged keeps its ids
    # (and so its answer); the fix graph's spots count only where the fix changed something.
    carried = [spot for spot in base.spots if not (_spot_targets(spot) & edited)]
    carried_ids = {spot.spot_id for spot in carried}
    spots = carried + [
        spot for spot in fixed.spots if spot.spot_id not in carried_ids and _spot_targets(spot) & edited
    ]
    new = base.model_copy(
        update={
            "version": base.version + 1,
            "source": "user",
            "origin": origin,
            "script": fixed.script,
            "edit_plan": fixed.edit_plan,
            "seg_contexts": fixed.seg_contexts,
            "transcript_ctx": fixed.transcript_ctx,
            "checks": checks,
            "spots": _stored_spots(spots),
            "issues": issues_of(checks),
        }
    )
    await conn.execute(
        "insert into proposals (workspace_id, run_id, version, source, origin, script, edit_plan,"
        " seg_contexts, transcript_ctx, checks, spots)"
        " values (%s, %s, %s, 'user', %s, %s, %s, %s, %s, %s, %s)",
        (
            run.workspace_id,
            run.id,
            new.version,
            origin,
            Jsonb(new.script.model_dump(mode="json")),
            Jsonb(new.edit_plan.model_dump(mode="json")),
            Jsonb([item.model_dump(mode="json") for item in new.seg_contexts]),
            Jsonb(new.transcript_ctx.model_dump(mode="json")),
            Jsonb([item.model_dump(mode="json") for item in new.checks]),
            Jsonb([spot.model_dump(mode="json") for spot in new.spots]),
        ),
    )
    return new


def _failed_items(checks: list[CheckResult]) -> set[tuple[str, str]]:
    return {
        (check.name, where)
        for check in checks
        if not check.passed and check.name != REVIEWER_CHECK and check.name not in SOFT_CHECKS
        for where in ([issue.where for issue in check.issues] or [""])
    }


async def retry_voice(conn: Conn, run: RunRef, version: int, failures: dict[str, int]) -> None:
    """Re-enqueue the voice task for blocks whose clip failed. The stage names the failure counts, so
    a retry after a new failure is a new task while a double click is the same one."""
    if run.status != "awaiting_review":
        raise NotReviewable(f"run is {run.status}, not awaiting_review")
    key = ",".join(f"{block_id}={count}" for block_id, count in sorted(failures.items()))
    digest = hashlib.sha256(key.encode()).hexdigest()[:12]
    await enqueue(
        conn,
        workspace_id=run.workspace_id,
        run_id=run.id,
        queue="post-io",
        stage=f"voice:v{version}:retry:{digest}",
        attempt=run.attempt,
        payload={"run_id": str(run.id), "stage": "voice", "version": version, "attempt": run.attempt},
    )
