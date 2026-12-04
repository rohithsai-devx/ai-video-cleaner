import { describe, expect, it } from "vitest";
import type { Op } from "@/api/types";
import { firstDraft } from "./fixtures";
import { applyOps, idCounter, type OpsContext } from "./ops";
import type { Doc } from "./doc";

const base = () => firstDraft().doc;
const ctx = (doc: Doc): OpsContext => ({
  duration: 150,
  newId: idCounter(doc).next,
});
function ok(doc: Doc, ops: Op[]) {
  const res = applyOps(doc, ops, ctx(doc));
  if (!res.ok) throw new Error(`unexpected invalid op ${res.index}: ${res.message}`);
  return res;
}
function bad(doc: Doc, ops: Op[]) {
  const res = applyOps(doc, ops, ctx(doc));
  if (res.ok) throw new Error("expected invalid_op");
  return res;
}

describe("first draft fixture", () => {
  it("has 3 clips, 5 lines, a zoom and a start title", () => {
    const d = base();
    expect(d.clips.map((c) => c.id)).toEqual(["c1", "c2", "c3"]);
    expect(d.lines).toHaveLength(5);
    expect(d.effects.zooms).toHaveLength(1);
    expect(d.effects.title_cards[0]).toMatchObject({ at: "start", dur: 2.5 });
    expect(d.clips[0]!.label).toMatch(/Sales By Region/);
  });
});

describe("clip ops", () => {
  it("trim keeps a null edge and validates the span", () => {
    const d = base();
    expect(
      ok(d, [{ op: "clip.trim", clip_id: "c1", start: 14, end: null }]).doc.clips[0]!.src,
    ).toEqual([14, 37]);
    expect(bad(d, [{ op: "clip.trim", clip_id: "c1", start: 30, end: 20 }]).message).toMatch(
      /before/,
    );
    expect(bad(d, [{ op: "clip.trim", clip_id: "c3", start: null, end: 151 }]).message).toMatch(
      /inside/,
    );
    expect(bad(d, [{ op: "clip.trim", clip_id: "c1", start: null, end: 70 }]).message).toMatch(
      /overlaps clip c2/,
    );
    expect(bad(d, [{ op: "clip.trim", clip_id: "nope", start: 1 }]).message).toMatch(
      /no clip nope/,
    );
  });

  it("split assigns a new id, moves later lines by offset, keeps the freeze at the end", () => {
    const d = base();
    d.clips[0]!.freeze_s = 1;
    const res = ok(d, [{ op: "clip.split", clip_id: "c1", at: 24 }]);
    expect(res.changed).toEqual(["c1", "c4"]);
    const [c1, c4] = res.doc.clips;
    expect(c1).toMatchObject({ id: "c1", src: [12, 24], freeze_s: 0 });
    expect(c4).toMatchObject({ id: "c4", src: [24, 37], speed: 1.5, freeze_s: 1 });
    // first part is (24-12)/1.5 = 8 s of output: l1 (0.3) stays, l2 (7.5) stays
    expect(res.doc.lines.filter((l) => l.clip_id === "c4")).toEqual([]);
    const res2 = ok(d, [{ op: "clip.split", clip_id: "c1", at: 20 }]); // first part 5.333 s
    const moved = res2.doc.lines.find((l) => l.id === "l2")!;
    expect(moved.clip_id).toBe("c4");
    expect(moved.offset).toBeCloseTo(7.5 - 8 / 1.5, 3);
    expect(bad(d, [{ op: "clip.split", clip_id: "c1", at: 12 }]).message).toMatch(
      /inside the clip/,
    );
  });

  it("delete removes the clip and its lines", () => {
    const res = ok(base(), [{ op: "clip.delete", clip_id: "c2" }]);
    expect(res.doc.clips.map((c) => c.id)).toEqual(["c1", "c3"]);
    expect(res.doc.lines.some((l) => l.clip_id === "c2")).toBe(false);
    expect(res.changed).toEqual(["c2", "l3", "l4"]);
  });

  it("move reorders and checks the index", () => {
    expect(
      ok(base(), [{ op: "clip.move", clip_id: "c3", index: 0 }]).doc.clips.map((c) => c.id),
    ).toEqual(["c3", "c1", "c2"]);
    expect(bad(base(), [{ op: "clip.move", clip_id: "c3", index: 3 }]).message).toMatch(/index/);
  });

  it("add inserts at the index with a server id and refuses source overlap", () => {
    const res = ok(base(), [{ op: "clip.add", src: [40, 50], index: 1 }]);
    expect(res.changed).toEqual(["c4"]);
    expect(res.doc.clips[1]).toMatchObject({ id: "c4", src: [40, 50], speed: 1, freeze_s: 0 });
    expect(bad(base(), [{ op: "clip.add", src: [30, 50], index: 0 }]).message).toMatch(
      /overlaps clip c1/,
    );
    expect(bad(base(), [{ op: "clip.add", src: [-1, 5], index: 0 }]).message).toMatch(/between/);
  });

  it("speed checks speed and freeze limits", () => {
    expect(
      ok(base(), [{ op: "clip.speed", clip_id: "c2", speed: 2, freeze_s: 1.5 }]).doc.clips[1],
    ).toMatchObject({
      speed: 2,
      freeze_s: 1.5,
    });
    expect(
      bad(base(), [{ op: "clip.speed", clip_id: "c2", speed: 4.5, freeze_s: 0 }]).message,
    ).toMatch(/speed/);
    expect(
      bad(base(), [{ op: "clip.speed", clip_id: "c2", speed: 1, freeze_s: 6 }]).message,
    ).toMatch(/freeze/);
  });
});

describe("line ops", () => {
  it("set, add, move, delete", () => {
    const d = base();
    expect(ok(d, [{ op: "line.set", line_id: "l1", text: "Hi." }]).doc.lines[0]!.text).toBe("Hi.");
    const added = ok(d, [{ op: "line.add", clip_id: "c3", offset: 1, text: "New." }]);
    expect(added.changed).toEqual(["l6"]);
    const moved = ok(d, [{ op: "line.move", line_id: "l1", clip_id: "c2", offset: 2 }]);
    expect(moved.doc.lines[0]).toMatchObject({ clip_id: "c2", offset: 2 });
    expect(ok(d, [{ op: "line.delete", line_id: "l5" }]).doc.lines).toHaveLength(4);
  });

  it("validates text length, ids and offsets", () => {
    const d = base();
    expect(bad(d, [{ op: "line.set", line_id: "l1", text: "x".repeat(501) }]).message).toMatch(
      /500/,
    );
    expect(bad(d, [{ op: "line.set", line_id: "l9", text: "x" }]).message).toMatch(/no line l9/);
    expect(bad(d, [{ op: "line.add", clip_id: "c9", offset: 0, text: "x" }]).message).toMatch(
      /no clip c9/,
    );
    expect(bad(d, [{ op: "line.move", line_id: "l1", clip_id: "c1", offset: -1 }]).message).toMatch(
      /offset/,
    );
  });
});

describe("settings and effects ops", () => {
  it("voice.set keeps the voice when voice_id is null and refuses unknown voices", () => {
    expect(ok(base(), [{ op: "voice.set", mode: "original" }]).doc.voice).toEqual({
      mode: "original",
      voice_id: "coral",
    });
    expect(
      bad(base(), [{ op: "voice.set", mode: "ai", voice_id: "zed" as never }]).message,
    ).toMatch(/voice_id must be one of/);
  });

  it("captions.set merges fields", () => {
    expect(ok(base(), [{ op: "captions.set", style: "bold" }]).doc.captions).toEqual({
      enabled: true,
      style: "bold",
      position: "bottom",
    });
  });

  it("zoom.upsert adds, updates, validates limits and overlap; zoom.delete", () => {
    const added = ok(base(), [
      { op: "zoom.upsert", ease_s: 0.4, src: [70, 72], x: 0.3, y: 0.4, scale: 1.5 },
    ]);
    expect(added.changed).toEqual(["z2"]);
    const updated = ok(base(), [
      { op: "zoom.upsert", ease_s: 0.4, id: "z1", src: [13, 15], x: 0.5, y: 0.5, scale: 3 },
    ]);
    expect(updated.doc.effects.zooms[0]).toMatchObject({ id: "z1", src: [13, 15], scale: 3 });
    expect(
      bad(base(), [{ op: "zoom.upsert", ease_s: 0.4, src: [15, 25], x: 0.5, y: 0.5, scale: 2 }])
        .message,
    ).toMatch(/overlaps zoom z1/);
    expect(
      bad(base(), [{ op: "zoom.upsert", ease_s: 0.4, src: [70, 72], x: 1.2, y: 0.5, scale: 2 }])
        .message,
    ).toMatch(/x must/);
    expect(
      bad(base(), [{ op: "zoom.upsert", ease_s: 0.4, src: [70, 72], x: 0.5, y: 0.5, scale: 5 }])
        .message,
    ).toMatch(/scale/);
    expect(
      bad(base(), [
        { op: "zoom.upsert", ease_s: 0.4, id: "z7", src: [70, 72], x: 0.5, y: 0.5, scale: 2 },
      ]).message,
    ).toMatch(/no zoom/);
    expect(ok(base(), [{ op: "zoom.delete", id: "z1" }]).doc.effects.zooms).toEqual([]);
    expect(bad(base(), [{ op: "zoom.delete", id: "z9" }]).message).toMatch(/no zoom/);
  });

  it("style.set patches cursor and background with limits", () => {
    const res = ok(base(), [{ op: "style.set", background: { enabled: true, padding: 0.1 } }]);
    expect(res.doc.effects.background).toMatchObject({
      enabled: true,
      padding: 0.1,
      fill: "#1b1e24",
    });
    expect(res.changed).toEqual(["background"]);
    expect(bad(base(), [{ op: "style.set", background: { padding: 0.5 } }]).message).toMatch(
      /padding/,
    );
    expect(bad(base(), [{ op: "style.set", background: { fill: "red" } }]).message).toMatch(/fill/);
  });

  it("title.upsert and title.delete", () => {
    const res = ok(base(), [{ op: "title.upsert", at: "end", text: "Thanks", dur: 2 }]);
    expect(res.changed).toEqual(["t2"]);
    expect(
      bad(base(), [{ op: "title.upsert", at: "end", text: "Thanks", dur: 7 }]).message,
    ).toMatch(/dur/);
    expect(bad(base(), [{ op: "title.upsert", at: "end", text: "", dur: 2 }]).message).toMatch(
      /empty/,
    );
    expect(ok(base(), [{ op: "title.delete", id: "t1" }]).doc.effects.title_cards).toEqual([]);
  });
});

describe("all or none", () => {
  it("rejects the whole patch with the failing index and leaves the doc unchanged", () => {
    const d = base();
    const before = JSON.stringify(d);
    const res = bad(d, [
      { op: "line.set", line_id: "l1", text: "changed" },
      { op: "clip.delete", clip_id: "c2" },
      { op: "clip.speed", clip_id: "c1", speed: 9, freeze_s: 0 },
    ]);
    expect(res.index).toBe(2);
    expect(JSON.stringify(d)).toBe(before);
  });
});
