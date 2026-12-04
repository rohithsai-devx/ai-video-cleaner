import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { VideoEvent } from "@/api/types";
import { videoBus } from "./bus";
import { mockConfig } from "./clock";
import { db } from "./db";
import { checkout, patchDraft, redo, saveVersion, undo } from "./drafts";
import { IDS, resetMocks } from "./seed";
import { draftView, versionList } from "./views";

const V = IDS.sample;
const rev = () => db.drafts.get(V)!.rev;

beforeEach(() => {
  vi.useFakeTimers();
  mockConfig.latency = false;
  resetMocks({ processing: false });
});
afterEach(() => vi.useRealTimers());

describe("seeded draft", () => {
  it("is based on v2, clean, with no history", () => {
    const view = draftView(V)!;
    expect(view).toMatchObject({
      rev: 5,
      base_version_id: IDS.v2,
      dirty: false,
      can_undo: false,
      can_redo: false,
    });
    expect(view.media.voice).toEqual({ lines_ready: 5, lines_pending: 0, lines_failed: 0 });
  });
});

describe("patch", () => {
  it("applies ops as one rev, marks dirty and announces draft.changed", () => {
    const events: VideoEvent[] = [];
    videoBus(V).subscribe((e) => events.push(e));
    const res = patchDraft(
      V,
      5,
      [{ op: "line.set", line_id: "l2", text: "Type the new name." }],
      "user",
    );
    expect(res).toMatchObject({ kind: "ok", rev: 6, changed: ["l2"] });
    expect(draftView(V)).toMatchObject({ dirty: true, can_undo: true });
    expect(events).toContainEqual({ type: "draft.changed", data: { rev: 6, by: "user" } });
  });

  it("refuses a stale base_rev and invalid ops without changing the rev", () => {
    expect(patchDraft(V, 4, [], "user")).toMatchObject({
      kind: "stale",
      code: "stale_rev",
      rev: 5,
    });
    expect(patchDraft(V, 5, [{ op: "clip.delete", clip_id: "c9" }], "user")).toMatchObject({
      kind: "invalid",
      index: 0,
    });
    expect(rev()).toBe(5);
  });

  it("makes changed lines pending, then ready with audio.ready 1.5-3 s later", () => {
    const events: VideoEvent[] = [];
    videoBus(V).subscribe((e) => events.push(e));
    patchDraft(V, 5, [{ op: "line.set", line_id: "l2", text: "Type the new name." }], "user");
    expect(draftView(V)!.doc.lines.find((l) => l.id === "l2")!.audio).toEqual({
      status: "pending",
      dur: null,
      url: null,
    });
    vi.advanceTimersByTime(3000);
    const audio = draftView(V)!.doc.lines.find((l) => l.id === "l2")!.audio!;
    expect(audio).toMatchObject({ status: "ready", url: "/voice-samples/coral.mp3" });
    expect(audio.dur).toBeCloseTo(4 / 3.07, 2);
    expect(events.some((e) => e.type === "audio.ready" && e.data.line_id === "l2")).toBe(true);
  });

  it("gives lines no audio outside ai mode", () => {
    patchDraft(V, 5, [{ op: "voice.set", mode: "none" }], "user");
    expect(draftView(V)!.doc.lines.every((l) => l.audio === null)).toBe(true);
  });
});

describe("concurrent and preview edits", () => {
  it("previews a split without consuming IDs or changing the draft", () => {
    const ops = [{ op: "clip.split", clip_id: "c1", at: 20, temp_id: "tmp_right" }] as const;
    const preview = patchDraft(V, 5, [...ops], "user", true);
    expect(preview).toMatchObject({
      kind: "ok",
      rev: 5,
      dry_run: true,
      created: [{ temp_id: "tmp_right", id: "new:0" }],
    });
    expect(draftView(V)).toMatchObject({ rev: 5, can_undo: false });
    expect(patchDraft(V, 5, [...ops], "user")).toMatchObject({
      kind: "ok",
      rev: 6,
      dry_run: false,
      created: [{ temp_id: "tmp_right", id: "c4" }],
    });
  });

  it("rebases unrelated agent edits and reports a same-clip conflict", () => {
    expect(
      patchDraft(V, 5, [{ op: "clip.rename", clip_id: "c1", label: "Human edit" }], "user"),
    ).toMatchObject({ kind: "ok", rev: 6 });
    const agent = { op: "clip.rename", clip_id: "c2", label: "Agent edit" } as const;
    expect(patchDraft(V, 5, [agent], "user")).toMatchObject({
      kind: "stale",
      rev: 6,
      conflicts: [],
    });
    expect(patchDraft(V, 5, [agent], "agent")).toMatchObject({ kind: "ok", rev: 7 });
    expect(patchDraft(V, 5, [{ ...agent, clip_id: "c1" }], "agent")).toMatchObject({
      kind: "stale",
      rev: 7,
      conflicts: [{ id: "c1" }],
      draft: { rev: 7 },
    });
  });
});

describe("undo / redo", () => {
  it("each PATCH is one step; a new PATCH clears redo", () => {
    patchDraft(V, 5, [{ op: "clip.delete", clip_id: "c3" }], "user");
    patchDraft(V, 6, [{ op: "captions.set", enabled: false }], "user");
    let r = undo(V, 7);
    expect(r.kind === "ok" && r.view).toMatchObject({ rev: 8, can_undo: true, can_redo: true });
    expect(db.drafts.get(V)!.doc.captions.enabled).toBe(true);
    r = undo(V, 8);
    expect(db.drafts.get(V)!.doc.clips).toHaveLength(3);
    expect(r.kind === "ok" && r.view.dirty).toBe(false);
    r = redo(V, 9);
    expect(db.drafts.get(V)!.doc.clips).toHaveLength(2);
    patchDraft(V, 10, [{ op: "line.delete", line_id: "l1" }], "user");
    expect(draftView(V)!.can_redo).toBe(false);
    expect(undo(V, 3)).toMatchObject({ kind: "stale", code: "stale_rev", rev: 11 });
  });
});

describe("checkout and save", () => {
  it("refuses unsaved changes unless discard, then bases the draft on the version", () => {
    patchDraft(V, 5, [{ op: "clip.delete", clip_id: "c3" }], "user");
    expect(checkout(V, IDS.v3, false)).toEqual({ kind: "unsaved" });
    const r = checkout(V, IDS.v3, true);
    expect(r.kind === "ok" && r.view).toMatchObject({ base_version_id: IDS.v3, dirty: false });
    expect(db.drafts.get(V)!.doc.captions.style).toBe("bold");
    expect(db.videos.get(V)!.head_version_n).toBe(3);
  });

  it("save commits a version whose parent is the base, moves the base and clears dirty", () => {
    checkout(V, IDS.v1, false);
    patchDraft(V, 6, [{ op: "clip.delete", clip_id: "c2" }], "user");
    const saved = saveVersion(V, 7, "No category part");
    expect(saved).toMatchObject({ kind: "ok", n: 4 });
    const id = saved.kind === "ok" ? saved.id : "";
    expect(draftView(V)).toMatchObject({ base_version_id: id, dirty: false });
    const v4 = versionList(V).find((v) => v.n === 4)!;
    expect(v4).toMatchObject({ parent_id: IDS.v1, author: "user", name: "No category part" });
    expect(v4.summary).toMatchObject({ clips_removed: 1, lines_edited: 2, voice_changed: false });
    expect(v4.summary.length_delta_s).toBeCloseTo(-19, 0);
    expect(saveVersion(V, 1, "x")).toMatchObject({ kind: "stale", code: "stale_rev", rev: 7 });
  });

  it("summarizes the seeded tree against parents", () => {
    const [v1, v2, v3] = versionList(V);
    expect(v1!.summary.lines_edited).toBe(0);
    expect(v2!.summary).toMatchObject({ lines_edited: 1, clips_removed: 0 });
    expect(v3!.summary).toMatchObject({ voice_changed: true, captions_changed: true });
    expect(v3!.parent_id).toBe(IDS.v1);
  });
});
