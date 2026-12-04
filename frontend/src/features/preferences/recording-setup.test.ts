import { describe, expect, it } from "vitest";
import type { Preferences } from "@/api/types";
import {
  INTENT_MAX,
  cleanIntent,
  patchSection,
  samePreferences,
  shouldSave,
  toInput,
  toSetup,
} from "./recording-setup";

const prefs: Preferences = {
  voice: { mode: "ai", voice_id: "coral" },
  cleanup: { pauses: true, filler: true, retakes: true, slow_parts: true },
  captions: { enabled: true, style: "box" },
  style: { zoom: true, cursor_highlight: true, background: false },
};

describe("patchSection", () => {
  it("changes one field of one section and leaves the rest", () => {
    const next = patchSection(prefs, "cleanup", { filler: false });
    expect(next.cleanup).toEqual({ pauses: true, filler: false, retakes: true, slow_parts: true });
    expect(next.voice).toBe(prefs.voice);
    expect(prefs.cleanup.filler).toBe(true);
  });
});

describe("toInput", () => {
  it("copies every field and drops anything extra", () => {
    const withExtra = { ...prefs, voice: { ...prefs.voice, extra: 1 } } as Preferences;
    expect(toInput(withExtra)).toEqual(prefs);
  });
});

describe("samePreferences / shouldSave", () => {
  it("compares by value", () => {
    expect(samePreferences(prefs, structuredClone(prefs))).toBe(true);
    expect(samePreferences(prefs, patchSection(prefs, "style", { zoom: false }))).toBe(false);
  });

  it("saves only when remembered and changed", () => {
    const changed = patchSection(prefs, "captions", { style: "bold" });
    expect(shouldSave(true, prefs, changed)).toBe(true);
    expect(shouldSave(false, prefs, changed)).toBe(false);
    expect(shouldSave(true, prefs, structuredClone(prefs))).toBe(false);
  });
});

describe("cleanIntent / toSetup", () => {
  it("trims, nulls empty text and cuts to the limit", () => {
    expect(cleanIntent("  for support  ")).toBe("for support");
    expect(cleanIntent("   ")).toBeNull();
    expect(cleanIntent("x".repeat(INTENT_MAX + 5))).toHaveLength(INTENT_MAX);
  });

  it("builds the POST /videos setup", () => {
    expect(toSetup(" demo ", prefs)).toEqual({ intent: "demo", settings: prefs });
  });
});
