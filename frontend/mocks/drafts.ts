import type { DraftPatched, DraftView, Op, StaleRev } from "@/api/types";
import { emitVideo } from "./bus";
import { nowIso, uuid } from "./clock";
import { db, versionsOf, type DraftRow } from "./db";
import { cloneDoc, type Doc } from "./doc";
import { applyOps, countersFor, idsFrom, placeholderIds } from "./ops";
import { contextFor, docView, draftView, isDirty, issuesFor, planFor } from "./views";
import { requestVoice } from "./voice";

/**
 * The draft service (design §9, §10, §11): PATCH ops as one undo step with CAS on rev, undo/redo,
 * checkout and save version. Both user PATCHes and the agent simulator go through `patchDraft`.
 */
const HISTORY = 100;

export type PatchResult =
  | ({ kind: "ok" } & DraftPatched)
  | ({ kind: "stale" } & StaleRev)
  | { kind: "invalid"; index: number; message: string }
  | { kind: "missing" };

export function createDraft(
  videoId: string,
  doc: Doc,
  baseVersionId: string | null,
  rev = 1,
): DraftRow {
  const row: DraftRow = {
    video_id: videoId,
    rev,
    base_version_id: baseVersionId,
    doc: cloneDoc(doc),
    past: [],
    future: [],
    counters: countersFor(doc),
    revisions: new Map([[rev, doc]]),
  };
  db.drafts.set(videoId, row);
  return row;
}

function commit(draft: DraftRow, doc: Doc, by: "agent" | "user"): void {
  draft.doc = doc;
  draft.rev += 1;
  draft.revisions.set(draft.rev, doc);
  requestVoice(draft.video_id, doc);
  emitVideo(draft.video_id, { type: "draft.changed", data: { rev: draft.rev, by } });
}

function stale(
  draft: DraftRow,
  conflicts: StaleRev["conflicts"] = [],
): PatchResult & { kind: "stale" } {
  return {
    kind: "stale",
    code: "stale_rev",
    message: "The draft changed while you were editing.",
    rev: draft.rev,
    conflicts,
    draft: draftView(draft.video_id)!,
  };
}

function resources(doc: Doc): Map<string, unknown> {
  const { zooms, blurs, title_cards, ...settings } = doc.effects;
  return new Map<string, unknown>([
    ...[...doc.clips, ...doc.lines, ...zooms, ...blurs, ...title_cards].map(
      (item) => [item.id, item] as const,
    ),
    ["clip_order", doc.clips.map((c) => c.id)],
    ["voice", doc.voice],
    ["audio", doc.audio],
    ["captions", doc.captions],
    ...Object.entries(settings),
  ]);
}

function conflictsFor(draft: DraftRow, baseRev: number, ops: Op[]): StaleRev["conflicts"] {
  const base = draft.revisions.get(baseRev);
  if (!base) return [{ id: "draft", fields: null }];
  const before = resources(base);
  const now = resources(draft.doc);
  const touched = new Set<string>();
  for (const op of ops) {
    if (!op || typeof op.op !== "string") continue;
    for (const key of ["id", "clip_id", "line_id"] as const) {
      if (key in op) {
        const id: unknown = Reflect.get(op, key);
        if (typeof id === "string") touched.add(id);
      }
    }
    if (op.op === "clip.split" || op.op === "clip.delete") {
      for (const line of [...base.lines, ...draft.doc.lines])
        if (line.clip_id === op.clip_id) touched.add(line.id);
    }
    if (["clip.add", "clip.split", "clip.delete", "clip.move"].includes(op.op))
      touched.add("clip_order");
    if (op.op === "style.set") {
      if (op.cursor) touched.add("cursor");
      if (op.background) touched.add("background");
    } else if (op.op.endsWith(".set") && op.op !== "line.set") {
      touched.add(op.op.split(".")[0]!);
    }
    if (op.op === "title.upsert") {
      for (const card of [...base.effects.title_cards, ...draft.doc.effects.title_cards])
        if (card.at === op.at) touched.add(card.id);
    }
  }
  return [...touched]
    .filter((id) => JSON.stringify(before.get(id)) !== JSON.stringify(now.get(id)))
    .map((id) => ({ id, fields: null }));
}

export function patchDraft(
  videoId: string,
  baseRev: number,
  ops: Op[],
  by: "agent" | "user",
  dryRun = false,
): PatchResult {
  const draft = db.drafts.get(videoId);
  if (!draft) return { kind: "missing" };
  if (baseRev !== draft.rev) {
    const conflicts = conflictsFor(draft, baseRev, ops);
    if (by === "user" || conflicts.length) return stale(draft, conflicts);
  }
  const counters = { ...draft.counters };
  const result = applyOps(draft.doc, ops, {
    duration: contextFor(videoId).video.duration,
    newId: dryRun ? placeholderIds() : idsFrom(counters),
  });
  if (!result.ok) return { kind: "invalid", index: result.index, message: result.message };

  const key = (issue: DraftView["issues"][number]) => JSON.stringify([issue.rule, issue.ids]);
  const previous = new Set(issuesFor(docView(draft.doc), planFor(videoId, draft.doc)).map(key));
  if (!dryRun) {
    draft.counters = counters;
    draft.past.push(draft.doc);
    if (draft.past.length > HISTORY) draft.past.shift();
    draft.future = [];
    commit(draft, result.doc, by);
  }
  const doc = docView(result.doc);
  const playback = planFor(videoId, result.doc);
  const issues = issuesFor(doc, playback);
  return {
    kind: "ok",
    rev: draft.rev,
    doc,
    playback,
    dry_run: dryRun,
    changed: result.changed,
    created: result.created,
    issues: {
      introduced: issues.filter((issue) => !previous.has(key(issue))),
      existing: issues.filter((issue) => previous.has(key(issue))),
    },
  };
}

export type ViewResult =
  { kind: "ok"; view: DraftView } | ({ kind: "stale" } & StaleRev) | { kind: "missing" };

function step(videoId: string, baseRev: number, dir: "undo" | "redo"): ViewResult {
  const draft = db.drafts.get(videoId);
  if (!draft) return { kind: "missing" };
  if (baseRev !== draft.rev) return stale(draft);
  const from = dir === "undo" ? draft.past : draft.future;
  const to = dir === "undo" ? draft.future : draft.past;
  const doc = from.pop();
  if (doc) {
    to.push(draft.doc);
    commit(draft, doc, "user");
  }
  return { kind: "ok", view: draftView(videoId)! };
}

export const undo = (videoId: string, baseRev: number) => step(videoId, baseRev, "undo");
export const redo = (videoId: string, baseRev: number) => step(videoId, baseRev, "redo");

export type CheckoutResult = ViewResult | { kind: "unsaved" } | { kind: "no_version" };

/** Replaces the draft with a version's doc (one undo step); refuses unsaved changes unless `discard`. */
export function checkout(videoId: string, versionId: string, discard: boolean): CheckoutResult {
  const draft = db.drafts.get(videoId);
  if (!draft) return { kind: "missing" };
  const version = db.versions.get(versionId);
  if (!version || version.video_id !== videoId) return { kind: "no_version" };
  if (isDirty(videoId) && !discard) return { kind: "unsaved" };
  draft.past.push(draft.doc);
  draft.future = [];
  draft.base_version_id = version.id;
  commit(draft, cloneDoc(version.doc), "user");
  setHead(videoId);
  return { kind: "ok", view: draftView(videoId)! };
}

export type SaveResult =
  { kind: "ok"; id: string; n: number } | ({ kind: "stale" } & StaleRev) | { kind: "missing" };

/** Commits the draft as a version whose parent is the draft's base; the base moves to it. */
export function saveVersion(
  videoId: string,
  baseRev: number,
  name: string,
  author: "agent" | "user" = "user",
): SaveResult {
  const draft = db.drafts.get(videoId);
  if (!draft) return { kind: "missing" };
  if (baseRev !== draft.rev) return stale(draft);
  const n = Math.max(0, ...versionsOf(videoId).map((v) => v.n)) + 1;
  const id = uuid();
  db.versions.set(id, {
    id,
    video_id: videoId,
    n,
    parent_id: draft.base_version_id,
    name: name.trim() || `Version ${n}`,
    author,
    created_at: nowIso(),
    doc: cloneDoc(draft.doc),
  });
  draft.base_version_id = id;
  setHead(videoId);
  return { kind: "ok", id, n };
}

/** videos.head_version_n follows the version the draft is based on. */
function setHead(videoId: string): void {
  const video = db.videos.get(videoId);
  const draft = db.drafts.get(videoId);
  const base = draft?.base_version_id ? db.versions.get(draft.base_version_id) : undefined;
  if (video && base)
    db.videos.set(videoId, { ...video, head_version_n: base.n, updated_at: nowIso() });
}
