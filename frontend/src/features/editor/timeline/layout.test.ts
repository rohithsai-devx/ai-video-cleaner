import { describe, expect, it } from "vitest";
import { testDoc, testPlan } from "./fixtures";
import {
  deleteOp,
  effectBlocks,
  fitPps,
  moveOp,
  pxToTime,
  rangeMention,
  selectionStart,
  splitTarget,
  ticks,
  trimBounds,
  trimOp,
  trimmedSpan,
  videoBlocks,
  voiceBlocks,
} from "./layout";

describe("scale and ticks", () => {
  it("fits the timeline and clamps px → time", () => {
    const pps = fitPps(700, 17.5);
    expect(pps).toBe(40);
    expect(pxToTime(80, pps, 17.5)).toBe(2);
    expect(pxToTime(-5, pps, 17.5)).toBe(0);
    expect(pxToTime(9999, pps, 17.5)).toBe(17.5);
  });

  it("puts labelled majors at least 70 px apart", () => {
    const ts = ticks(17.5, 40); // major step 2s (80 px), minors every 0.4s
    const majors = ts.filter((x) => x.major).map((x) => x.t);
    expect(majors.slice(0, 3)).toEqual([0, 2, 4]);
    expect(ts.length).toBeGreaterThan(majors.length);
    expect(ts.at(-1)!.t).toBeLessThanOrEqual(17.5);
  });
});

describe("blocks", () => {
  it("lays out video units with labels and held time", () => {
    const v = videoBlocks(testPlan, testDoc);
    expect(v.map((b) => b.label)).toEqual(["1 · Open app", "2 · Invite", "3 · Done"]);
    expect(v[0]).toMatchObject({ start: 2, end: 4.5, movingEnd: 4, heldS: 0.5 });
    expect(v[2]).toMatchObject({ movingEnd: 16.5, heldS: 0.5 });
  });

  it("lays out voice lines with status and an estimate when the duration is unknown", () => {
    const v = voiceBlocks(testPlan, testDoc);
    expect(v[0]).toMatchObject({ id: "l1", start: 2, end: 4.5, status: "ready" });
    expect(v[1]).toMatchObject({ id: "l2", start: 4.5, end: 6.1, status: "pending" });
  });

  it("lists title cards and zooms in time order", () => {
    expect(effectBlocks(testPlan).map((b) => [b.kind, b.id, b.label])).toEqual([
      ["title", "t1", "Title · Setup"],
      ["zoom", "z1", "Zoom 2×"],
    ]);
  });
});

describe("split", () => {
  it("splits at the source second under the playhead, respecting speed", () => {
    expect(splitTarget(testPlan, 3)).toEqual({ clipId: "c1", at: 12 });
    expect(splitTarget(testPlan, 6)).toEqual({ clipId: "c2", at: 21.5 });
  });

  it("is not available on a title card, a hold or the clip's edges", () => {
    expect(splitTarget(testPlan, 1)).toBeNull();
    expect(splitTarget(testPlan, 4.2)).toBeNull(); // held part of c1
    expect(splitTarget(testPlan, 2)).toBeNull(); // first frame of c1
    expect(splitTarget(testPlan, 17.2)).toBeNull(); // past the last clip
  });
});

describe("delete and selection", () => {
  it("maps each selection kind to its delete op", () => {
    expect(deleteOp({ kind: "clip", id: "c1" })).toEqual({ op: "clip.delete", clip_id: "c1" });
    expect(deleteOp({ kind: "line", id: "l1" })).toEqual({ op: "line.delete", line_id: "l1" });
    expect(deleteOp({ kind: "zoom", id: "z1" })).toEqual({ op: "zoom.delete", id: "z1" });
    expect(deleteOp({ kind: "title", id: "t1" })).toEqual({ op: "title.delete", id: "t1" });
    expect(deleteOp({ kind: "range", out: [1, 2] })).toBeNull();
    expect(deleteOp(null)).toBeNull();
  });

  it("finds where a selection starts", () => {
    expect(selectionStart(testPlan, { kind: "clip", id: "c2" })).toBe(4.5);
    expect(selectionStart(testPlan, { kind: "zoom", id: "z1" })).toBe(5.5);
    expect(selectionStart(testPlan, { kind: "range", out: [8, 3] })).toBe(3);
    expect(selectionStart(testPlan, { kind: "line", id: "nope" })).toBeNull();
  });
});

describe("trim", () => {
  const c1 = testDoc.clips[0]!;
  const c2 = testDoc.clips[1]!;

  it("bounds a trim by neighbouring source spans and the recording", () => {
    expect(trimBounds(testDoc.clips, "c2", 60)).toEqual([14, 30]);
    expect(trimBounds(testDoc.clips, "c1", 60)).toEqual([0, 20]);
    expect(trimBounds(testDoc.clips, "c3", 60)).toEqual([28, 60]);
  });

  it("converts px to source seconds through speed", () => {
    // 40 px at 40 pps = 1 output second = 2 source seconds at speed 2.
    expect(trimmedSpan(c1, "start", 40, 40, [0, 20])).toEqual([12, 14]);
    expect(trimmedSpan(c1, "end", -40, 40, [0, 20])).toEqual([10, 12]);
  });

  it("clamps to the bounds and a minimal length", () => {
    expect(trimmedSpan(c2, "start", -400, 40, [14, 30])).toEqual([14, 28]);
    expect(trimmedSpan(c2, "end", 400, 40, [14, 30])).toEqual([20, 30]);
    expect(trimmedSpan(c2, "start", 4000, 40, [14, 30])).toEqual([27.9, 28]);
  });

  it("emits clip.trim for the dragged edge only", () => {
    expect(trimOp(c2, "start", [21, 28])).toEqual({ op: "clip.trim", clip_id: "c2", start: 21 });
    expect(trimOp(c2, "end", [20, 26])).toEqual({ op: "clip.trim", clip_id: "c2", end: 26 });
    expect(trimOp(c2, "end", [20, 28])).toBeNull();
  });
});

describe("move", () => {
  it("drops a clip at the index its middle passes", () => {
    // c1 middle 3.25; dragging +6s → 9.25, past c2's middle (8.5) but not c3's (14.75).
    expect(moveOp(testPlan.units, 0, 240, 40)).toEqual({
      op: "clip.move",
      clip_id: "c1",
      index: 1,
    });
    expect(moveOp(testPlan.units, 2, -600, 40)).toEqual({
      op: "clip.move",
      clip_id: "c3",
      index: 0,
    });
    expect(moveOp(testPlan.units, 1, 20, 40)).toBeNull();
  });
});

describe("range mention", () => {
  it("merges the source spans under an output range into one span", () => {
    expect(rangeMention(testPlan, [3, 6])).toEqual({ kind: "range", src: [12, 21.5] });
    expect(rangeMention(testPlan, [0, 1])).toBeNull();
  });
});
