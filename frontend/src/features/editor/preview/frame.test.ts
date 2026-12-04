import { describe, expect, it } from "vitest";
import type { MediaView, PlaybackPlan } from "@/api/types";
import {
  activeBlurs,
  activeCaption,
  activeClicks,
  activeLines,
  activeTitle,
  aspectOf,
  blurNumbers,
  fitFrame,
} from "./frame";

const plan = {
  mezz_url: "m.mp4",
  duration: 20,
  units: [],
  lines: [
    { line_id: "l1", out_start: 2, audio_url: "a1.mp3", dur: 3 },
    { line_id: "l2", out_start: 6, audio_url: null, dur: 2 },
  ],
  captions: [{ out_start: 2, out_end: 5, text: "Hello" }],
  effects: {
    zooms: [],
    blurs: [
      { id: "b2", out_start: 8, out_end: 9, rect: { x: 0, y: 0, w: 0.1, h: 0.1 }, strength: 1 },
      { id: "b1", out_start: 3, out_end: 5, rect: { x: 0, y: 0, w: 0.1, h: 0.1 }, strength: 1 },
      { id: "b1", out_start: 6, out_end: 7, rect: { x: 0, y: 0, w: 0.1, h: 0.1 }, strength: 1 },
    ],
    clicks: [{ out_t: 4, x: 0.5, y: 0.5, source: "vision" }],
    title_cards: [{ id: "t1", at: "start", text: "Intro", out_start: 0, out_end: 2 }],
  },
} as unknown as PlaybackPlan;

describe("frame", () => {
  it("fits the frame by width or height", () => {
    const wide = fitFrame({ w: 1600, h: 600 }, 16 / 9);
    expect(wide.w).toBeCloseTo((600 * 16) / 9);
    expect(wide.h).toBe(600);
    const tall = fitFrame({ w: 800, h: 900 }, 16 / 9);
    expect(tall.w).toBe(800);
    expect(tall.h).toBeCloseTo(450);
    expect(fitFrame({ w: 0, h: 900 }, 16 / 9)).toEqual({ w: 0, h: 0 });
  });

  it("uses the source aspect, 16:9 when unknown", () => {
    expect(aspectOf(null)).toBeCloseTo(16 / 9);
    expect(aspectOf({ source: { w: 1000, h: 1000 } } as MediaView)).toBe(1);
  });

  it("takes the crop's aspect on the source frame", () => {
    const media = { source: { w: 1920, h: 1080 } } as MediaView;
    expect(aspectOf(media, { w: 0.5, h: 1 })).toBeCloseTo(960 / 1080);
    expect(aspectOf(null, { w: 1, h: 0.5 })).toBeCloseTo(32 / 9);
  });

  it("finds active blurs and numbers blurs by first appearance", () => {
    expect(activeBlurs(plan, 4).map((b) => b.id)).toEqual(["b1"]);
    expect(activeBlurs(plan, 5)).toEqual([]);
    expect([...blurNumbers(plan)]).toEqual([
      ["b1", 1],
      ["b2", 2],
    ]);
  });

  it("finds the title card and caption at t", () => {
    expect(activeTitle(plan, 1)?.id).toBe("t1");
    expect(activeTitle(plan, 2)).toBeNull();
    expect(activeCaption(plan, 4.9)?.text).toBe("Hello");
    expect(activeCaption(plan, 5)).toBeNull();
  });

  it("grows click rings over their duration", () => {
    expect(activeClicks(plan, 3.9, 0.5)).toEqual([]);
    expect(activeClicks(plan, 4.25, 0.5)[0]?.progress).toBeCloseTo(0.5);
    expect(activeClicks(plan, 4.5, 0.5)).toEqual([]);
  });

  it("starts line audio mid-way and skips lines without audio", () => {
    expect(activeLines(plan, 3.5)).toEqual([{ line: plan.lines[0], offset: 1.5 }]);
    expect(activeLines(plan, 6.5)).toEqual([]);
    expect(activeLines(plan, 5)).toEqual([]);
  });
});
