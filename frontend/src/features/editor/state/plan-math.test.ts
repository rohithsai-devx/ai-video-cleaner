import { describe, expect, it } from "vitest";
import type { PlaybackPlan } from "@/api/types";
import { clipStart, formatTime, outTimeOf, sourceAt, sourceSpans } from "./plan-math";

const plan = {
  mezz_url: "x",
  duration: 14,
  units: [
    { clip_id: "c1", src: [10, 14], speed: 2, freeze_s: 0, hold_s: 1, out_start: 2, out_end: 5 },
    { clip_id: "c2", src: [20, 28], speed: 1, freeze_s: 0, hold_s: 0, out_start: 5, out_end: 13 },
  ],
  lines: [],
  captions: [],
  effects: {
    zooms: [],
    clicks: [],
    title_cards: [{ id: "t1", at: "start", text: "Hi", out_start: 0, out_end: 2 }],
  },
} as unknown as PlaybackPlan;

describe("plan math", () => {
  it("formats times", () => {
    expect(formatTime(0)).toBe("0:00");
    expect(formatTime(75.4)).toBe("1:15");
    expect(formatTime(75.46, true)).toBe("1:15.4");
    expect(formatTime(3725)).toBe("1:02:05");
  });

  it("maps output time to title cards, moving source, holds and the end", () => {
    expect(sourceAt(plan, 1)).toMatchObject({ kind: "title", id: "t1" });
    expect(sourceAt(plan, 3)).toMatchObject({ kind: "unit", index: 0, src: 12, moving: true });
    expect(sourceAt(plan, 4.5)).toMatchObject({ kind: "unit", index: 0, src: 14, moving: false });
    expect(sourceAt(plan, 6)).toMatchObject({ kind: "unit", index: 1, src: 21 });
    expect(sourceAt(plan, 13.5)).toEqual({ kind: "end" });
  });

  it("maps clips and source seconds to output time", () => {
    expect(clipStart(plan, "c2")).toBe(5);
    expect(outTimeOf(plan, "c1", 12)).toBe(3);
    expect(outTimeOf(plan, "c1", 99)).toBe(4);
    expect(outTimeOf(plan, "nope", 1)).toBeNull();
  });

  it("turns an output range into source spans, skipping holds", () => {
    expect(sourceSpans(plan, 3, 6)).toEqual([
      [12, 14],
      [20, 21],
    ]);
  });
});
