import type { EditDocView, PlaybackPlan } from "@/api/types";

/** A small draft + plan shared by the timeline tests (not shipped: only *.test files import it). */
export const testDoc = {
  schema: 1,
  audio: { source_gain_db: 0, narration_gain_db: 0, normalize: false },
  clips: [
    { id: "c1", src: [10, 14], speed: 2, freeze_s: 0, label: "Open app" },
    { id: "c2", src: [20, 28], speed: 1, freeze_s: 0, label: "Invite" },
    { id: "c3", src: [30, 34], speed: 1, freeze_s: 0.5, label: "Done" },
  ],
  lines: [
    {
      id: "l1",
      clip_id: "c1",
      offset: 0,
      text: "Open the app",
      audio: { status: "ready", dur: 2.5, url: "a1.mp3" },
    },
    {
      id: "l2",
      clip_id: "c2",
      offset: 0,
      text: "Invite your team now",
      audio: { status: "pending", dur: null, url: null },
    },
  ],
  voice: { mode: "ai", voice_id: "leo" },
  captions: { enabled: true, style: "box", position: "bottom" },
  effects: {
    blurs: [],
    crop: null,
    zooms: [{ id: "z1", src: [21, 23], x: 0.8, y: 0.2, scale: 2, ease_s: 0.4 }],
    cursor: { highlight: true, smooth: false },
    background: { enabled: false, fill: "#1b1e24", padding: 0.06, radius: 12 },
    title_cards: [{ id: "t1", at: "start", text: "Setup", dur: 2 }],
  },
} as unknown as EditDocView;

export const testPlan = {
  audio: { source_gain: 1, narration_gain: 1 },
  mezz_url: "mezz.mp4",
  duration: 17.5,
  units: [
    {
      clip_id: "c1",
      src: [10, 14],
      speed: 2,
      freeze_s: 0,
      hold_s: 0.5,
      out_start: 2,
      out_end: 4.5,
    },
    {
      clip_id: "c2",
      src: [20, 28],
      speed: 1,
      freeze_s: 0,
      hold_s: 0,
      out_start: 4.5,
      out_end: 12.5,
    },
    {
      clip_id: "c3",
      src: [30, 34],
      speed: 1,
      freeze_s: 0.5,
      hold_s: 0,
      out_start: 12.5,
      out_end: 17,
    },
  ],
  lines: [
    { line_id: "l1", out_start: 2, audio_url: "a1.mp3", dur: 2.5 },
    { line_id: "l2", out_start: 4.5, audio_url: null, dur: null },
  ],
  captions: [{ out_start: 2, out_end: 4.5, text: "Open the app" }],
  effects: {
    blurs: [],
    crop: null,
    zooms: [{ id: "z1", out_start: 5.5, out_end: 7.5, x: 0.8, y: 0.2, scale: 2, ease_s: 0.4 }],
    cursor: { highlight: true, smooth: false },
    background: { enabled: false, fill: "#1b1e24", padding: 0.06, radius: 12 },
    title_cards: [{ id: "t1", at: "start", text: "Setup", out_start: 0, out_end: 2 }],
    clicks: [],
    model: {
      blur: { max_radius: 0.03, corner_radius: 0.004 },
      loudness: { target_lufs: -14, max_gain_db: 12 },
      zoom: { ease_s: 0.4, curve: "smoothstep" },
      captions: {
        box: {
          font_size: 0.042,
          font_weight: 500,
          uppercase: false,
          color: "#ffffff",
          background: "#000000b3",
          outline: null,
          max_chars_per_line: 42,
        },
        bold: {
          font_size: 0.055,
          font_weight: 800,
          uppercase: true,
          color: "#ffffff",
          background: null,
          outline: "#000000",
          max_chars_per_line: 28,
        },
        minimal: {
          font_size: 0.036,
          font_weight: 400,
          uppercase: false,
          color: "#ffffff",
          background: null,
          outline: "#00000099",
          max_chars_per_line: 48,
        },
      },
      click_ring: { radius: 0.03, dur_s: 0.5, color: "#ffffff" },
      title_card: { font_size: 0.07, font_weight: 600, color: "#ffffff", background: "#111317" },
    },
  },
} as unknown as PlaybackPlan;
