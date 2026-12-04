import { describe, expect, it } from "vitest";
import type { LineAudio, Op } from "@/api/types";
import { SAMPLE_INDEX, type Doc, type Line } from "./doc";
import { applyFixture, firstDraft } from "./fixtures";
import { buildPlan, EFFECT_MODEL, estimateDur } from "./plan";

function plan(
  doc: Doc,
  audio: (l: Line) => LineAudio | null = () => ({ status: "pending", dur: null, url: null }),
) {
  return buildPlan({
    doc,
    mezzUrl: "/sample.mp4",
    words: SAMPLE_INDEX.words,
    utterances: SAMPLE_INDEX.utterances,
    clicks: SAMPLE_INDEX.clicks,
    audioOf: (l) => (doc.voice.mode === "ai" ? audio(l) : null),
  });
}
const draft = () => firstDraft().doc;
const withOps = (ops: Op[]) => applyFixture(draft(), ops);

describe("units and timing", () => {
  it("puts the start title card first and units in clip order, scaled by speed", () => {
    const p = plan(draft());
    expect(p.effects.title_cards[0]).toMatchObject({ at: "start", out_start: 0, out_end: 2.5 });
    expect(p.units.map((u) => u.clip_id)).toEqual(["c1", "c2", "c3"]);
    const [c1, c2] = p.units;
    expect(c1!.out_start).toBe(2.5);
    expect(c1!.out_end - c1!.out_start).toBeCloseTo(25 / 1.5, 2);
    expect(c2!.out_start).toBe(c1!.out_end);
    expect(p.mezz_url).toBe("/sample.mp4");
    expect(p.effects.model).toEqual(EFFECT_MODEL);
  });

  it("holds the last frame only when AI narration runs past the clip", () => {
    const p = plan(draft());
    const c3 = p.units[2]!;
    // l5: 12 words / 2.6 = 4.615 s from offset 0.2 over a 3 s clip
    expect(c3.hold_s).toBeCloseTo(0.2 + estimateDur(draft().lines[4]!.text) - 3, 2);
    expect(c3.out_end - c3.out_start).toBeCloseTo(3 + c3.hold_s, 3);
    expect(p.units[0]!.hold_s).toBe(0);
    expect(plan(withOps([{ op: "voice.set", mode: "original" }])).units[2]!.hold_s).toBe(0);
  });

  it("uses real audio duration when ready", () => {
    const p = plan(draft(), (l) =>
      l.id === "l5" ? { status: "ready", dur: 2, url: "/a.mp3" } : null,
    );
    expect(p.units[2]!.hold_s).toBe(0);
    const l5 = p.lines.find((l) => l.line_id === "l5")!;
    expect(l5).toMatchObject({ audio_url: "/a.mp3", dur: 2 });
    const pending = plan(draft()).lines.find((l) => l.line_id === "l5")!;
    expect(pending.audio_url).toBeNull();
  });

  it("adds freeze time and places lines at unit start + offset", () => {
    const p = plan(withOps([{ op: "clip.speed", clip_id: "c2", speed: 2, freeze_s: 1 }]));
    const c2 = p.units[1]!;
    expect(c2.out_end - c2.out_start).toBeCloseTo(19 / 2 + 1, 3);
    expect(p.lines.find((l) => l.line_id === "l4")!.out_start).toBeCloseTo(c2.out_start + 6, 3);
  });

  it("puts an end title card last and counts it in the duration", () => {
    const p = plan(withOps([{ op: "title.upsert", at: "end", text: "Thanks", dur: 2 }]));
    const end = p.effects.title_cards.find((c) => c.at === "end")!;
    expect(end.out_start).toBe(p.units[2]!.out_end);
    expect(p.duration).toBeCloseTo(end.out_end, 3);
  });
});

describe("captions", () => {
  it("ai: line texts timed by line audio", () => {
    const p = plan(draft());
    expect(p.captions).toHaveLength(5);
    expect(p.captions[0]).toMatchObject({ out_start: 2.8, text: draft().lines[0]!.text });
    expect(p.captions[0]!.out_end).toBeCloseTo(2.8 + estimateDur(draft().lines[0]!.text), 3);
  });

  it("none: reading speed, cut at the clip end", () => {
    const p = plan(withOps([{ op: "voice.set", mode: "none" }]));
    expect(p.captions[0]!.out_end).toBeCloseTo(2.8 + 13 / 2.5, 3);
    const last = p.captions[4]!;
    expect(last.out_end).toBe(p.units[2]!.out_end); // 4.8 s of reading, clipped to the 3 s clip
  });

  it("original: source words under kept clips, one caption per utterance", () => {
    const p = plan(withOps([{ op: "voice.set", mode: "original" }]));
    expect(p.captions).toHaveLength(2); // u1 and u2 fall in c1; nothing is said in c2 or c3
    expect(p.captions[0]!.out_start).toBeCloseTo(2.5 + (13.82 - 12) / 1.5, 3);
    expect(p.captions[1]!.text).toBe("This one is from Silk Sperry 2");
  });

  it("disabled captions give none", () => {
    expect(plan(withOps([{ op: "captions.set", enabled: false }])).captions).toEqual([]);
  });
});

describe("effects mapping", () => {
  it("maps zooms through their unit and drops them when the source is cut", () => {
    const z = plan(draft()).effects.zooms[0]!;
    expect(z.out_start).toBeCloseTo(2.5 + 0.5 / 1.5, 3);
    expect(z.out_end).toBeCloseTo(2.5 + 8 / 1.5, 3);
    expect(plan(withOps([{ op: "clip.delete", clip_id: "c1" }])).effects.zooms).toEqual([]);
  });

  it("maps clicks inside kept clips to output time", () => {
    const p = plan(draft());
    expect(p.effects.clicks).toHaveLength(6);
    expect(p.effects.clicks[0]).toMatchObject({ out_t: 3.3, source: "vision" });
    const trimmed = plan(withOps([{ op: "clip.trim", clip_id: "c3", start: 136, end: null }]));
    expect(trimmed.effects.clicks.some((c) => c.out_t > trimmed.units[2]!.out_start)).toBe(false);
  });
});
