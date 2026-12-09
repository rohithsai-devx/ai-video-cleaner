"""Transactional ownership of draft revisions, history, and saved versions."""

from dataclasses import dataclass, replace
from hashlib import sha256
from json import dumps
from typing import Literal
from uuid import UUID

from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from app.contracts.editdoc import EditDoc, Issue
from app.contracts.errors import UnsavedChanges
from app.edits.media import PlaybackInputs, audio_views, read_playback
from app.edits.ops import apply_ops, conflicts_for
from app.edits.playback import build_playback, issues_for
from app.edits.schemas import (
    Author,
    Conflict,
    Created,
    DraftPatch,
    DraftPatched,
    DraftView,
    StaleRev,
    VersionCreated,
    VersionListItem,
    VersionSummary,
    WriteIssues,
)
from app.shared.db import Conn
from app.shared.errors import ApiProblem, not_found
from app.shared.storage import GcsStorage

_HISTORY = 100


def _doc_json(doc: EditDoc) -> Jsonb:
    return Jsonb(doc.model_dump(mode="json", by_alias=True))


def _digest(doc: EditDoc) -> str:
    payload = dumps(doc.model_dump(mode="json", by_alias=True), sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


async def _queue_audio(conn: Conn, workspace_id: UUID, video_id: UUID, doc: EditDoc) -> None:
    if doc.voice.mode == "ai" and doc.lines:
        from app.voice.service import queue_narration

        await queue_narration(conn, workspace_id=workspace_id, video_id=video_id, doc=doc)


async def create_initial_draft(
    conn: Conn, workspace_id: UUID, video_id: UUID, doc: EditDoc, *, name: str = "Initial draft"
) -> UUID:
    """Seed the draft and immutable v1 in the caller's preprocess transaction."""
    await conn.execute(
        "select id from videos where workspace_id = %s and id = %s for update", (workspace_id, video_id)
    )
    cur = await conn.execute(
        "select id from edit_versions where workspace_id = %s and video_id = %s and n = 1",
        (workspace_id, video_id),
    )
    existing = await cur.fetchone()
    if existing is not None:
        return existing["id"]
    cur = await conn.execute(
        """insert into edit_versions (workspace_id, video_id, n, name, author, doc, doc_sha)
           values (%s, %s, 1, %s, 'agent', %s, %s) returning id""",
        (workspace_id, video_id, name, _doc_json(doc), _digest(doc)),
    )
    version = await cur.fetchone()
    assert version is not None
    await conn.execute(
        """insert into edit_drafts (workspace_id, video_id, base_version_id, rev, doc, history_cursor)
           values (%s, %s, %s, 1, %s, 1)""",
        (workspace_id, video_id, version["id"], _doc_json(doc)),
    )
    await conn.execute(
        """insert into edit_draft_revs (workspace_id, video_id, rev, doc, actor, history_pos)
           values (%s, %s, 1, %s, 'agent', 1)""",
        (workspace_id, video_id, _doc_json(doc)),
    )
    await _queue_audio(conn, workspace_id, video_id, doc)
    return version["id"]


async def _draft(conn: Conn, video_id: UUID, *, write: bool = False) -> DictRow:
    cur = await conn.execute(
        """select d.*, v.duration_s
           from edit_drafts d join videos v on (v.workspace_id, v.id) = (d.workspace_id, d.video_id)
           where d.video_id = %s"""
        + (" for update of d" if write else " for share of d"),
        (video_id,),
    )
    row = await cur.fetchone()
    if row is None:
        raise not_found("draft")
    return row


async def _history_bounds(conn: Conn, video_id: UUID) -> tuple[int, int]:
    cur = await conn.execute(
        """select min(history_pos) as first, max(history_pos) as last
           from edit_draft_revs where video_id = %s""",
        (video_id,),
    )
    bounds = await cur.fetchone()
    assert bounds is not None and bounds["first"] is not None
    return bounds["first"], bounds["last"]


@dataclass(frozen=True)
class DraftSnapshot:
    row: DictRow
    first: int
    last: int
    inputs: PlaybackInputs

    async def build(self, storage: GcsStorage) -> DraftView:
        ((doc, playback, media),) = await self.inputs.build(storage)
        return DraftView(
            rev=self.row["rev"],
            base_version_id=str(self.row["base_version_id"]),
            dirty=self.row["dirty"],
            can_undo=self.first < self.row["history_cursor"],
            can_redo=self.row["history_cursor"] < self.last,
            doc=doc,
            playback=playback,
            media=media,
            issues=issues_for(doc, playback),
        )


class StaleDraft(Exception):
    def __init__(self, snapshot: DraftSnapshot, conflicts: list[Conflict]) -> None:
        self.snapshot = snapshot
        self.conflicts = conflicts

    async def problem(self, storage: GcsStorage) -> ApiProblem:
        draft = await self.snapshot.build(storage)
        return ApiProblem(
            409,
            StaleRev(
                message="The draft changed while you were editing.",
                rev=draft.rev,
                conflicts=self.conflicts,
                draft=draft,
            ),
        )


async def _snapshot(conn: Conn, row: DictRow) -> DraftSnapshot:
    video_id = row["video_id"]
    first, last = await _history_bounds(conn, video_id)
    inputs = await read_playback(conn, video_id, [EditDoc.model_validate(row["doc"])])
    return DraftSnapshot(row, first, last, inputs)


async def get_draft(conn: Conn, video_id: UUID) -> DraftSnapshot:
    return await _snapshot(conn, await _draft(conn, video_id))


async def _commit(
    conn: Conn,
    row: DictRow,
    doc: EditDoc,
    *,
    cursor: int,
    append: bool,
    by: Author,
    base_version_id: UUID | None = None,
    turn_id: UUID | None = None,
    narration: EditDoc | None = None,
) -> DictRow:
    video_id = row["video_id"]
    base = base_version_id or row["base_version_id"]
    cur = await conn.execute(
        """update edit_drafts d set rev = d.rev + 1, doc = %s, history_cursor = %s, base_version_id = %s,
                  dirty = (v.doc_sha <> %s)
           from edit_versions v where d.video_id = %s and d.rev = %s
             and (v.workspace_id, v.video_id, v.id) = (d.workspace_id, d.video_id, %s)
           returning d.*""",
        (_doc_json(doc), cursor, base, _digest(doc), video_id, row["rev"], base),
    )
    updated = await cur.fetchone()
    assert updated is not None  # Every writer holds this draft's row lock.
    if append:
        await conn.execute(
            """update edit_draft_revs set history_pos = null where video_id = %s
               and (history_pos >= %s or history_pos <= %s)""",
            (video_id, cursor, cursor - _HISTORY),
        )
    await conn.execute(
        """insert into edit_draft_revs (workspace_id, video_id, rev, doc, actor, turn_id, history_pos)
           values (%s, %s, %s, %s, %s, %s, %s)""",
        (
            row["workspace_id"],
            video_id,
            updated["rev"],
            _doc_json(doc),
            by,
            turn_id,
            cursor if append else None,
        ),
    )
    # Active undo states may predate the recent revisions used for conflict comparison.
    await conn.execute(
        "delete from edit_draft_revs where video_id = %s and rev <= %s and history_pos is null",
        (video_id, updated["rev"] - _HISTORY),
    )
    await _queue_audio(conn, row["workspace_id"], video_id, narration if narration is not None else doc)
    return updated


def _issue_key(issue: Issue) -> tuple[str, tuple[str, ...]]:
    return issue.rule, tuple(issue.ids)


@dataclass(frozen=True)
class PatchSnapshot:
    rev: int
    dry_run: bool
    changed: list[str]
    created: list[Created]
    inputs: PlaybackInputs

    async def build(self, storage: GcsStorage) -> DraftPatched:
        (current_view, current_plan, _), (doc, playback, _) = await self.inputs.build(storage)
        previous = {_issue_key(issue) for issue in issues_for(current_view, current_plan)}
        issues = issues_for(doc, playback)
        return DraftPatched(
            rev=self.rev,
            dry_run=self.dry_run,
            doc=doc,
            playback=playback,
            changed=self.changed,
            created=self.created,
            issues=WriteIssues(
                introduced=[issue for issue in issues if _issue_key(issue) not in previous],
                existing=[issue for issue in issues if _issue_key(issue) in previous],
            ),
        )


async def patch_draft(
    conn: Conn,
    video_id: UUID,
    body: DraftPatch,
    *,
    by: Author = "user",
    turn_id: UUID | None = None,
) -> PatchSnapshot:
    row = await _draft(conn, video_id, write=not body.dry_run)
    current = EditDoc.model_validate(row["doc"])
    if row["rev"] != body.base_rev:
        cur = await conn.execute(
            "select doc from edit_draft_revs where video_id = %s and rev = %s and rev > %s",
            (video_id, body.base_rev, row["rev"] - _HISTORY),
        )
        base = await cur.fetchone()
        conflicts = conflicts_for(EditDoc.model_validate(base["doc"]) if base else None, current, body.ops)
        if by == "user" or conflicts:
            raise StaleDraft(await _snapshot(conn, row), conflicts)
    next_doc, changed, created = apply_ops(current, body.ops, row["duration_s"], dry_run=body.dry_run)
    inputs = await read_playback(conn, video_id, [current, next_doc])
    if not body.dry_run:
        narration = next_doc
        if next_doc.voice == current.voice:
            changed_ids = set(changed)
            narration = next_doc.model_copy(
                update={"lines": [line for line in next_doc.lines if line.id in changed_ids]}
            )
        row = await _commit(
            conn,
            row,
            next_doc,
            cursor=row["history_cursor"] + 1,
            append=True,
            by=by,
            turn_id=turn_id,
            narration=narration,
        )
        if narration.voice.mode == "ai" and narration.lines:
            next_views = await audio_views(conn, row["workspace_id"], [next_doc])
            inputs = replace(inputs, docs=[inputs.docs[0], *next_views])
    return PatchSnapshot(row["rev"], body.dry_run, changed, created, inputs)


async def step_history(
    conn: Conn,
    video_id: UUID,
    base_rev: int,
    direction: Literal[-1, 1],
) -> DraftSnapshot:
    row = await _draft(conn, video_id, write=True)
    if row["rev"] != base_rev:
        raise StaleDraft(await _snapshot(conn, row), [])
    cursor = row["history_cursor"] + direction
    cur = await conn.execute(
        "select doc from edit_draft_revs where video_id = %s and history_pos = %s", (video_id, cursor)
    )
    snapshot = await cur.fetchone()
    if snapshot is not None:
        row = await _commit(
            conn, row, EditDoc.model_validate(snapshot["doc"]), cursor=cursor, append=False, by="user"
        )
    return await _snapshot(conn, row)


async def checkout(
    conn: Conn,
    video_id: UUID,
    version_id: UUID,
    discard: bool,
) -> DraftSnapshot:
    row = await _draft(conn, video_id, write=True)
    cur = await conn.execute(
        "select doc from edit_versions where video_id = %s and id = %s", (video_id, version_id)
    )
    version = await cur.fetchone()
    if version is None:
        raise not_found("version")
    if row["dirty"] and not discard:
        raise ApiProblem(409, UnsavedChanges(message="Save or discard your unsaved draft changes."))
    row = await _commit(
        conn,
        row,
        EditDoc.model_validate(version["doc"]),
        cursor=row["history_cursor"] + 1,
        append=True,
        by="user",
        base_version_id=version_id,
    )
    return await _snapshot(conn, row)


async def save_version(
    conn: Conn,
    video_id: UUID,
    base_rev: int,
    name: str,
    user_id: UUID,
) -> VersionCreated:
    row = await _draft(conn, video_id, write=True)
    if row["rev"] != base_rev:
        raise StaleDraft(await _snapshot(conn, row), [])
    cur = await conn.execute(
        "select coalesce(max(n), 0) + 1 as n from edit_versions where video_id = %s", (video_id,)
    )
    number = await cur.fetchone()
    assert number is not None
    n = number["n"]
    cur = await conn.execute(
        """insert into edit_versions
             (workspace_id, video_id, parent_id, n, name, author, created_by, doc, doc_sha)
           values (%s, %s, %s, %s, %s, 'user', %s, %s, %s) returning id""",
        (
            row["workspace_id"],
            video_id,
            row["base_version_id"],
            n,
            name.strip() or f"Version {n}",
            user_id,
            Jsonb(row["doc"]),
            _digest(EditDoc.model_validate(row["doc"])),
        ),
    )
    version = await cur.fetchone()
    assert version is not None
    cur = await conn.execute(
        "update edit_drafts set base_version_id = %s, dirty = false where video_id = %s and rev = %s",
        (version["id"], video_id, base_rev),
    )
    assert cur.rowcount == 1
    return VersionCreated(id=str(version["id"]), n=n)


async def save_agent_version(conn: Conn, video_id: UUID, name: str = "AI draft") -> int | None:
    """Save a dirty agent draft as the next version. Unchanged drafts stay on their current version."""
    row = await _draft(conn, video_id, write=True)
    if not row["dirty"]:
        return None
    cur = await conn.execute(
        "select coalesce(max(n), 0) + 1 as n from edit_versions where video_id = %s",
        (video_id,),
    )
    number = await cur.fetchone()
    assert number is not None
    n = number["n"]
    doc = EditDoc.model_validate(row["doc"])
    cur = await conn.execute(
        """insert into edit_versions
             (workspace_id, video_id, parent_id, n, name, author, doc, doc_sha)
           values (%s, %s, %s, %s, %s, 'agent', %s, %s) returning id""",
        (
            row["workspace_id"],
            video_id,
            row["base_version_id"],
            n,
            name,
            _doc_json(doc),
            _digest(doc),
        ),
    )
    version = await cur.fetchone()
    assert version is not None
    cur = await conn.execute(
        "update edit_drafts set base_version_id = %s, dirty = false where video_id = %s and rev = %s",
        (version["id"], video_id, row["rev"]),
    )
    assert cur.rowcount == 1
    return n


def _version_info(row: DictRow) -> dict[str, object]:
    return {
        "id": str(row["id"]),
        "n": row["n"],
        "parent_id": str(row["parent_id"]) if row["parent_id"] else None,
        "name": row["name"],
        "author": row["author"],
        "created_at": row["created_at"],
    }


async def list_versions(conn: Conn, video_id: UUID) -> list[VersionListItem]:
    cur = await conn.execute("select workspace_id from videos where id = %s", (video_id,))
    video = await cur.fetchone()
    if not video:
        raise not_found("video")
    cur = await conn.execute("select * from edit_versions where video_id = %s order by n", (video_id,))
    rows = await cur.fetchall()
    docs = [EditDoc.model_validate(row["doc"]) for row in rows]
    views = await audio_views(conn, video["workspace_id"], docs)
    durations = {
        row["id"]: build_playback(view, mezz_url="").duration for row, view in zip(rows, views, strict=True)
    }
    by_id = {row["id"]: doc for row, doc in zip(rows, docs, strict=True)}
    items: list[VersionListItem] = []
    for row, doc in zip(rows, docs, strict=True):
        parent = by_id.get(row["parent_id"])
        clips = {clip.id for clip in doc.clips}
        parent_clips = {clip.id for clip in parent.clips} if parent else clips
        lines = {line.id: line for line in doc.lines}
        parent_lines = {line.id: line for line in parent.lines} if parent else lines
        summary = VersionSummary(
            clips_added=len(clips - parent_clips),
            clips_removed=len(parent_clips - clips),
            length_delta_s=round(durations[row["id"]] - durations[row["parent_id"]], 1) if parent else 0,
            lines_edited=sum(
                lines.get(id_) != parent_lines.get(id_) for id_ in lines.keys() | parent_lines.keys()
            ),
            voice_changed=parent is not None and doc.voice != parent.voice,
            captions_changed=parent is not None and doc.captions != parent.captions,
            effects_changed=parent is not None and doc.effects != parent.effects,
        )
        items.append(VersionListItem.model_validate({**_version_info(row), "summary": summary}))
    return items


async def get_version(conn: Conn, version_id: UUID) -> tuple[dict[str, object], PlaybackInputs]:
    cur = await conn.execute("select * from edit_versions where id = %s", (version_id,))
    row = await cur.fetchone()
    if row is None:
        raise not_found("version")
    return _version_info(row), await read_playback(
        conn, row["video_id"], [EditDoc.model_validate(row["doc"])]
    )
