import { describe, expect, it } from "vitest";
import { audioCue, buildWalk, locate, sourceToOutput } from "./preview-walk";

const units = [
  {
    // 0..4 s output: source 10..14 at 1x, then a 1 s hold of the last frame
    pieces: [{ src: [10, 14] as [number, number], speed: 1, freeze_s: 1 }],
    audio: "clip" as const,
    block_id: "b1",
    seconds: 5,
  },
  {
    // 5..7 s output: source 20..24 at 2x
    pieces: [{ src: [20, 24] as [number, number], speed: 2, freeze_s: 0 }],
    audio: "silence" as const,
    block_id: null,
    seconds: 2,
  },
];

describe("preview walk", () => {
  const walk = buildWalk(units);

  it("lays the units end to end in output time", () => {
    expect(walk.total).toBe(7);
    expect(walk.units.map((unit) => unit.outStart)).toEqual([0, 5]);
  });

  it("maps output time to the source time of the piece, a held frame to the piece end", () => {
    expect(locate(walk, 2)).toMatchObject({ unit: 0, sourceTime: 12, holding: false, speed: 1 });
    expect(locate(walk, 4.5)).toMatchObject({ unit: 0, sourceTime: 14, holding: true });
    expect(locate(walk, 6)).toMatchObject({ unit: 1, sourceTime: 22, holding: false, speed: 2 });
  });

  it("maps source time back to output time, jumping removed source to the next piece", () => {
    expect(sourceToOutput(walk, 12)).toBe(2);
    expect(sourceToOutput(walk, 22)).toBe(6);
    expect(sourceToOutput(walk, 16)).toBe(5);
    expect(sourceToOutput(walk, 99)).toBe(7);
  });

  it("plays the unit's clip from its start in AI voice and silence plays nothing", () => {
    const ai = { kind: "ai" as const, clips: { b1: { url: "/c1.wav" } } };
    expect(audioCue(walk, locate(walk, 1.5)!, ai)).toEqual({
      url: "/c1.wav",
      offset: 1.5,
      rate: 1,
    });
    expect(audioCue(walk, locate(walk, 6)!, ai)).toBeNull();
    const notReady = { kind: "ai" as const, clips: { b1: null } };
    expect(audioCue(walk, locate(walk, 1.5)!, notReady)).toBeNull();
  });

  it("plays the original audio at the same source span with My voice, silent while held", () => {
    const mine = { kind: "original" as const, url: "/audio.wav" };
    expect(audioCue(walk, locate(walk, 2)!, mine)).toEqual({
      url: "/audio.wav",
      offset: 12,
      rate: 1,
    });
    expect(audioCue(walk, locate(walk, 4.5)!, mine)).toBeNull();
  });
});
