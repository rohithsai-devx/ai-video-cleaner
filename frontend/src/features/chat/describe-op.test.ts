import { describe, expect, it } from "vitest";
import type { Mention, OpOut } from "@/api/types";
import { describeOp, formatDb, formatSeconds, opMention } from "./describe-op";

const name = (m: Mention) => ("id" in m ? `${m.kind}:${m.id}` : "range");

describe("formatSeconds", () => {
  it("formats m:ss with tenths when needed", () => {
    expect(formatSeconds(0)).toBe("0:00");
    expect(formatSeconds(65)).toBe("1:05");
    expect(formatSeconds(5.5)).toBe("0:05.5");
    expect(formatSeconds(59.96)).toBe("1:00");
  });
});

const zoomBase = {
  src: [41, 44] as [number, number],
  x: 0.5,
  y: 0.5,
  scale: 2,
  ease_s: 0.4,
  temp_id: null,
};
const blurBase = {
  src: [12, 15] as [number, number],
  rect: { x: 0.1, y: 0.1, w: 0.3, h: 0.1 },
  strength: 0.6,
  temp_id: null,
};

describe("formatDb", () => {
  it("uses a real minus sign and a plus for boosts", () => {
    expect(formatDb(-3)).toBe("\u22123 dB");
    expect(formatDb(2)).toBe("+2 dB");
    expect(formatDb(0)).toBe("0 dB");
  });
});

describe("describeOp", () => {
  const cases: [OpOut, string, Mention | null][] = [
    [
      { op: "clip.trim", clip_id: "c1", start: 18, end: null },
      "Trimmed clip:c1 (start 0:18)",
      { kind: "clip", id: "c1" },
    ],
    [
      { op: "clip.split", clip_id: "c3", at: 60.5, temp_id: null },
      "Split clip:c3 at 1:00.5",
      { kind: "clip", id: "c3" },
    ],
    [{ op: "clip.delete", clip_id: "c5" }, "Removed clip:c5", { kind: "clip", id: "c5" }],
    [
      { op: "clip.move", clip_id: "c4", index: 1 },
      "Moved clip:c4 to position 2",
      { kind: "clip", id: "c4" },
    ],
    [
      { op: "clip.speed", clip_id: "c2", speed: 1.5, freeze_s: 0 },
      "Set clip:c2 to 1.5×",
      { kind: "clip", id: "c2" },
    ],
    [
      { op: "clip.add", src: [70, 80], index: 3, temp_id: null },
      "Added 1:10–1:20 back as clip 4",
      null,
    ],
    [
      { op: "line.set", line_id: "l3", text: "Hello" },
      "Rewrote line:l3: “Hello”",
      { kind: "line", id: "l3" },
    ],
    [
      { op: "line.add", clip_id: "c2", offset: 1, text: "New", temp_id: null },
      "Added a line: “New”",
      null,
    ],
    [
      { op: "line.move", line_id: "l3", clip_id: "c2", offset: 0 },
      "Moved line:l3",
      { kind: "line", id: "l3" },
    ],
    [{ op: "line.delete", line_id: "l4" }, "Deleted line:l4", { kind: "line", id: "l4" }],
    [{ op: "voice.set", mode: "ai", voice_id: "sage" }, "Voice: AI (sage)", null],
    [
      { op: "captions.set", enabled: true, style: "bold", position: null },
      "Captions: on, bold",
      null,
    ],
    [
      { op: "zoom.upsert", ...zoomBase, id: "z1" },
      "Changed zoom:z1 at 0:41–0:44 (2×)",
      { kind: "zoom", id: "z1" },
    ],
    [{ op: "zoom.upsert", ...zoomBase, id: null }, "Added a zoom at 0:41–0:44 (2×)", null],
    [{ op: "zoom.delete", id: "z1" }, "Removed zoom:z1", { kind: "zoom", id: "z1" }],
    [
      { op: "style.set", cursor: { highlight: true, smooth: null }, background: null },
      "Style: cursor",
      null,
    ],
    [
      { op: "title.upsert", id: null, temp_id: null, at: "start", text: "Intro", dur: 2 },
      "Added the intro title: “Intro”",
      null,
    ],
    [{ op: "title.delete", id: "t1" }, "Removed a title card", null],
    [
      { op: "title.upsert", id: "t1", temp_id: null, at: "end", text: "Thanks", dur: 2 },
      "Changed the outro title: “Thanks”",
      { kind: "title", id: "t1" },
    ],
    [
      { op: "clip.rename", clip_id: "c2", label: "Open settings" },
      "Renamed clip:c2 to “Open settings”",
      { kind: "clip", id: "c2" },
    ],
    [
      { op: "clip.rename", clip_id: "c2", label: "" },
      "Cleared the name of clip:c2",
      { kind: "clip", id: "c2" },
    ],
    [
      { op: "audio.set", narration_gain_db: -3, source_gain_db: null, normalize: null },
      "Set narration volume to \u22123 dB",
      null,
    ],
    [
      { op: "audio.set", narration_gain_db: null, source_gain_db: -12, normalize: false },
      "Set recording volume to \u221212 dB, loudness normalization off",
      null,
    ],
    [
      { op: "zoom.upsert", ...zoomBase, id: "z1", ease_s: 0.8 },
      "Changed zoom:z1 at 0:41–0:44 (2×, ease 0.8 s)",
      { kind: "zoom", id: "z1" },
    ],
    [{ op: "blur.upsert", ...blurBase, id: null }, "Added a blur box at 0:12–0:15", null],
    [
      { op: "blur.upsert", ...blurBase, id: "b1" },
      "Changed blur:b1 at 0:12–0:15",
      { kind: "blur", id: "b1" },
    ],
    [{ op: "blur.delete", id: "b1" }, "Removed a blur box", null],
    [{ op: "crop.set", rect: { x: 0, y: 0, w: 0.5, h: 0.5 } }, "Cropped the frame", null],
    [{ op: "crop.set", rect: null }, "Removed the crop", null],
  ];
  it.each(cases)("%o", (op, text, mention) => {
    expect(describeOp(op, name)).toBe(text);
    expect(opMention(op)).toEqual(mention);
  });
});
