import { describe, expect, it } from "vitest";
import type { EditDocView } from "@/api/types";
import { describeChanged, describeItem } from "./video-route";

const doc = {
  schema: 1,
  clips: [
    { id: "c1", src: [0, 5], speed: 1, freeze_s: 0, label: "" },
    { id: "c2", src: [6, 9], speed: 1, freeze_s: 0, label: "Invite" },
  ],
  lines: [{ id: "l1", clip_id: "c1", offset: 0, text: "Open the settings page", audio: null }],
  voice: { mode: "ai", voice_id: "coral" },
  captions: { enabled: true, style: "box", position: "bottom" },
  audio: { source_gain_db: 0, narration_gain_db: 0, normalize: true },
  effects: {
    zooms: [{ id: "z1", src: [1, 2], x: 0.5, y: 0.5, scale: 2, ease_s: 0.4 }],
    blurs: [
      { id: "b2", src: [7, 8], rect: { x: 0, y: 0, w: 0.2, h: 0.1 }, strength: 0.6 },
      { id: "b1", src: [1, 2], rect: { x: 0, y: 0, w: 0.2, h: 0.1 }, strength: 0.6 },
    ],
    crop: null,
    cursor: { highlight: false, smooth: false },
    background: { enabled: false, fill: "#1b1e24", padding: 0.06, radius: 12 },
    title_cards: [{ id: "t1", at: "start", text: "Setup", dur: 2 }],
  },
} as unknown as EditDocView;

describe("describeItem", () => {
  it("names every item kind in user terms", () => {
    expect(describeItem(doc, "clip", "c2")).toBe("Clip 2 · Invite");
    expect(describeItem(doc, "line", "l1")).toBe("Line “Open the settings page”");
    expect(describeItem(doc, "zoom", "z1")).toBe("Zoom 1");
    expect(describeItem(doc, "blur", "b2")).toBe("Blur 2"); // numbered by source time
    expect(describeItem(doc, "title", "t1")).toBe("Intro title “Setup”");
    expect(describeItem(doc, "clip", "gone")).toBeNull();
  });
});

describe("describeChanged", () => {
  it("names up to three items and counts the rest", () => {
    expect(describeChanged(doc, ["c1", "z1"])).toBe("Clip 1, Zoom 1");
    expect(describeChanged(doc, ["c1", "c2", "z1", "b1", "x"])).toBe(
      "Clip 1, Clip 2 · Invite, Zoom 1, 2 more changes",
    );
    expect(describeChanged(undefined, [])).toBe("the draft");
  });
});
