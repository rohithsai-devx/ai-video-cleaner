import { describe, expect, it } from "vitest";
import {
  addBackIndex,
  groupLines,
  hasDetectedClick,
  lineDuration,
  nextLineOffset,
  sourceGaps,
  zoomAtPlayhead,
} from "./panel-logic";
import { makeDoc, makePlan } from "./test-fixture";

describe("sourceGaps", () => {
  it("lists uncovered source spans, including the head and tail", () => {
    expect(sourceGaps(makeDoc().clips, 60)).toEqual([
      [0, 2],
      [10, 20],
      [30, 60],
    ]);
  });

  it("ignores slivers under 0.3 s and handles reordered, overlapping input", () => {
    const clips = [{ src: [5.2, 9] as [number, number] }, { src: [0.1, 5] as [number, number] }];
    expect(sourceGaps(clips, 9.2)).toEqual([]);
  });

  it("returns the whole recording when nothing is kept", () => {
    expect(sourceGaps([], 12)).toEqual([[0, 12]]);
  });
});

describe("addBackIndex", () => {
  const clips = makeDoc().clips; // c1 [2,10], c2 [20,30]
  it("puts a gap after its source predecessor", () => {
    expect(addBackIndex(clips, [10, 20])).toBe(1);
    expect(addBackIndex(clips, [30, 60])).toBe(2);
  });
  it("puts a leading gap before its source successor", () => {
    expect(addBackIndex(clips, [0, 2])).toBe(0);
  });
  it("follows the predecessor even when clips were reordered", () => {
    const reordered = [clips[1]!, clips[0]!]; // c2 first, then c1
    expect(addBackIndex(reordered, [10, 20])).toBe(2);
    expect(addBackIndex(reordered, [0, 2])).toBe(1);
    expect(addBackIndex([], [0, 5])).toBe(0);
  });
});

describe("groupLines / nextLineOffset", () => {
  it("groups lines under clips in output order", () => {
    const groups = groupLines(makeDoc(), makePlan());
    expect(groups.map((g) => [g.n, g.clip.id, g.lines.map((l) => l.id), g.unit?.hold_s])).toEqual([
      [1, "c1", ["l1"], 0],
      [2, "c2", ["l2"], 1.2],
    ]);
  });

  it("places a new line after the last line's estimated end, inside the clip", () => {
    const plan = makePlan();
    const [g1, g2] = groupLines(makeDoc(), plan);
    expect(nextLineOffset(g1!, plan, 2.5)).toBe(2.9); // 0.5 + 2.4 s of ready audio
    expect(nextLineOffset(g2!, plan, 2.5)).toBe(2); // 5 words ÷ 2.5 wps while pending
    expect(nextLineOffset({ ...g1!, lines: [] }, plan, 2.5)).toBe(0);
    const long = { ...g1!.lines[0]!, offset: 7, audio: null };
    expect(nextLineOffset({ ...g1!, lines: [long] }, plan, 2.5)).toBe(8); // clamped to the 8 s clip
  });

  it("prefers ready audio, then the plan, then the words estimate", () => {
    const plan = makePlan();
    const doc = makeDoc();
    expect(lineDuration(doc.lines[0]!, plan, 2.5)).toBe(2.4);
    plan.lines[1]!.dur = 3.1;
    expect(lineDuration(doc.lines[1]!, plan, 2.5)).toBe(3.1);
  });
});

describe("zoomAtPlayhead", () => {
  it("builds a 2.5 s zoom around the source second, centred on the nearest click", () => {
    const plan = makePlan();
    // output 11 → c2 at speed 2 → source 22; no zoom there, no click in span
    expect(zoomAtPlayhead(plan, [], 60, 11, 0.4)).toEqual({
      ok: true,
      op: {
        op: "zoom.upsert",
        id: null,
        src: [20.75, 23.25],
        x: 0.5,
        y: 0.5,
        scale: 2,
        ease_s: 0.4,
      },
    });
    // output 4.5 → source 4.5; click at out 5 (source 5) is inside the span
    expect(zoomAtPlayhead(plan, [], 60, 4.5, 0.4)).toEqual({
      ok: true,
      op: { op: "zoom.upsert", id: null, src: [3.25, 5.75], x: 0.7, y: 0.3, scale: 2, ease_s: 0.4 },
    });
  });

  it("trims against neighbouring zooms and refuses a covered moment", () => {
    const plan = makePlan();
    const zooms = makeDoc().effects.zooms; // z1 [4,6]
    expect(zoomAtPlayhead(plan, zooms, 60, 5, 0.4)).toEqual({
      ok: false,
      reason: "A zoom already covers this moment.",
    });
    const r = zoomAtPlayhead(plan, zooms, 60, 7, 0.4);
    expect(r.ok && r.op.op === "zoom.upsert" && r.op.src).toEqual([6, 8.25]);
  });

  it("clamps to the recording and refuses outside clips", () => {
    const plan = makePlan();
    const r = zoomAtPlayhead(plan, [], 60, 2.2, 0.4); // source 2.2
    expect(r.ok && r.op.op === "zoom.upsert" && r.op.src).toEqual([0.95, 3.45]);
    const short = zoomAtPlayhead(plan, [], 3, 2.2, 0.4); // a 3 s recording
    expect(short.ok && short.op.op === "zoom.upsert" && short.op.src).toEqual([0.5, 3]);
    expect(zoomAtPlayhead(plan, [], 60, 1, 0.4).ok).toBe(false); // title card
  });
});

describe("hasDetectedClick", () => {
  it("is true only for vision clicks in range", () => {
    const plan = makePlan();
    expect(hasDetectedClick(plan, 4, 6)).toBe(true);
    expect(hasDetectedClick(plan, 6, 9)).toBe(false);
  });
});
