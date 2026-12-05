import { vi } from "vitest";
import type { EditDocView, MediaView, PlaybackPlan } from "@/api/types";
import type { Selection } from "../state/editor-store";

/** The voice catalog GET /voices returns in the panel tests (wps measured per voice). */
export function makeVoices() {
  return {
    default_voice_id: "coral",
    voices: [
      { id: "coral", label: "Coral", hint: "Calm", sample_url: "/s/coral.mp3", wps: 2.5 },
      { id: "ash", label: "Ash", hint: "Warm", sample_url: "/s/ash.mp3", wps: 3.2 },
    ],
  };
}

/** Test-only fixture for the panel tests: two clips cut from a 60 s recording. */
export function makeDoc(): EditDocView {
  return {
    schema: 1,
    clips: [
      { id: "c1", src: [2, 10], speed: 1, freeze_s: 0, label: "Open settings" },
      { id: "c2", src: [20, 30], speed: 2, freeze_s: 0, label: "Invite team" },
    ],
    lines: [
      {
        id: "l1",
        clip_id: "c1",
        offset: 0.5,
        text: "Open the settings page.",
        audio: { status: "ready", dur: 2.4, url: "/a/l1.mp3" },
      },
      {
        id: "l2",
        clip_id: "c2",
        offset: 0,
        text: "Invite your team by email.",
        audio: { status: "pending", dur: null, url: null },
      },
    ],
    voice: { mode: "ai", voice_id: "coral" },
    captions: { enabled: true, style: "box", position: "bottom" },
    audio: { source_gain_db: 0, narration_gain_db: 0, normalize: true },
    effects: {
      zooms: [{ id: "z1", src: [4, 6], x: 0.8, y: 0.2, scale: 2.5, ease_s: 0.4 }],
      blurs: [
        { id: "b2", src: [24, 26], rect: { x: 0.5, y: 0.5, w: 0.2, h: 0.1 }, strength: 0.6 },
        { id: "b1", src: [3, 5], rect: { x: 0.1, y: 0.2, w: 0.3, h: 0.1 }, strength: 0.8 },
      ],
      crop: null,
      cursor: { highlight: true, smooth: false },
      background: { enabled: false, fill: "#1b1e24", padding: 0.06, radius: 12 },
      title_cards: [{ id: "t1", at: "start", text: "Workspace setup", dur: 2 }],
    },
  };
}

const capStyle = {
  color: "#ffffff",
  font_size: 42,
  font_weight: 600,
  max_chars_per_line: 42,
  outline: null,
  background: null,
  uppercase: false,
};

export function makePlan(): PlaybackPlan {
  return {
    mezz_url: "/m.mp4",
    audio: { source_gain: 1, narration_gain: 1 },
    duration: 15,
    units: [
      { clip_id: "c1", src: [2, 10], speed: 1, freeze_s: 0, hold_s: 0, out_start: 2, out_end: 10 },
      {
        clip_id: "c2",
        src: [20, 30],
        speed: 2,
        freeze_s: 0,
        hold_s: 1.2,
        out_start: 10,
        out_end: 16.2,
      },
    ],
    lines: [
      { line_id: "l1", out_start: 2.5, dur: 2.4, audio_url: "/a/l1.mp3", gain: 1 },
      { line_id: "l2", out_start: 10, dur: null, audio_url: null, gain: 1 },
    ],
    captions: [],
    effects: {
      zooms: [{ id: "z1", out_start: 4, out_end: 6, x: 0.8, y: 0.2, scale: 2.5, ease_s: 0.4 }],
      blurs: [
        {
          id: "b1",
          out_start: 3,
          out_end: 5,
          rect: { x: 0.1, y: 0.2, w: 0.3, h: 0.1 },
          strength: 0.8,
        },
        {
          id: "b2",
          out_start: 12,
          out_end: 13,
          rect: { x: 0.5, y: 0.5, w: 0.2, h: 0.1 },
          strength: 0.6,
        },
      ],
      crop: null,
      clicks: [{ out_t: 5, x: 0.7, y: 0.3, source: "vision" }],
      cursor: { highlight: true, smooth: false },
      background: { enabled: false, fill: "#1b1e24", padding: 0.06, radius: 12 },
      title_cards: [{ id: "t1", at: "start", text: "Workspace setup", out_start: 0, out_end: 2 }],
      model: {
        captions: {
          box: { ...capStyle, background: "#000000cc" },
          bold: { ...capStyle, font_weight: 800, uppercase: true, outline: "#000000" },
          minimal: { ...capStyle, font_weight: 500 },
        },
        click_ring: { color: "#ffffff", dur_s: 0.5, radius: 0.03 },
        title_card: { background: "#111111", color: "#ffffff", font_size: 64, font_weight: 700 },
        zoom: { curve: "smoothstep", ease_s: 0.4 },
        blur: { corner_radius: 0.004, max_radius: 0.03 },
        loudness: { target_lufs: -14, max_gain_db: 12 },
      },
    },
  };
}

export function makeMedia(): MediaView {
  return {
    source: { duration: 60, w: 1920, h: 1080, poster_url: "/poster.jpg", loudness_lufs: -20 },
    voice: { lines_ready: 1, lines_pending: 1, lines_failed: 0 },
  };
}

/** A stand-in for useEditor() with spies; tests set `selection` / `t` as needed. */
export function makeEditor(opts: { selection?: Selection; flashed?: string[]; t?: number } = {}) {
  const snap = { t: opts.t ?? 0, playing: false };
  return {
    selection: opts.selection ?? null,
    select: vi.fn(),
    flashed: new Set(opts.flashed ?? []),
    askAbout: vi.fn(),
    notify: vi.fn(),
    playhead: { seek: vi.fn(), get: () => snap, subscribe: () => () => {} },
  };
}
