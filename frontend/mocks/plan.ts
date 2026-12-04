import type {
  EffectModel,
  LineAudio,
  MediaView,
  PlaybackPlan,
  PlaybackUnit,
  PlaybackZoom,
} from "@/api/types";
import type { components } from "@/api/generated/schema";
import { round3, wordCount, type Doc, type IndexClick, type IndexWord, type Line } from "./doc";

type PlaybackCaption = components["schemas"]["PlaybackCaption"];
type PlaybackLine = components["schemas"]["PlaybackLine"];
type PlaybackClick = components["schemas"]["PlaybackClick"];
type PlaybackTitleCard = components["schemas"]["PlaybackTitleCard"];

import { wpsOf } from "./voice-catalog";
/** Reading speed for captions when voice is off (design §7). */
export const READING_WPS = 2.5;

/** Same values as backend/app/contracts/effects.py EFFECT_MODEL. */
export const EFFECT_MODEL: EffectModel = {
  zoom: { ease_s: 0.4, curve: "smoothstep" },
  blur: { max_radius: 0.03, corner_radius: 0.004 },
  loudness: { target_lufs: -14, max_gain_db: 12 },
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
};

export function estimateDur(text: string, voiceId = "coral"): number {
  return round3(Math.max(0.4, wordCount(text) / wpsOf(voiceId)));
}

export type PlanInput = {
  doc: Doc;
  loudnessLufs?: number | null;
  mezzUrl: string;
  words: IndexWord[];
  utterances: { id: string; start: number; end: number; text: string }[];
  clicks: IndexClick[];
  /** Line audio as read responses show it; null when the voice mode is not "ai". */
  audioOf: (line: Line) => LineAudio | null;
};

/** Seconds a line speaks: real audio duration when ready, else the words-per-second estimate. */
function lineDur(line: Line, audio: LineAudio | null, voiceId: string): number {
  return audio?.status === "ready" && audio.dur != null
    ? audio.dur
    : estimateDur(line.text, voiceId);
}

const movingLen = (u: { src: [number, number]; speed: number }) => (u.src[1] - u.src[0]) / u.speed;

/** Output time of source second `s` inside unit `u`'s moving part. */
const outOf = (u: PlaybackUnit, s: number) => u.out_start + (s - u.src[0]) / u.speed;

/** The PlaybackPlan for a doc (design §7, §10, §15). One timing function for preview and render. */
export function buildPlan(input: PlanInput): PlaybackPlan {
  const { doc } = input;
  const ai = doc.voice.mode === "ai";
  let t = 0;
  const titleCards: PlaybackTitleCard[] = [];
  for (const card of doc.effects.title_cards.filter((c) => c.at === "start")) {
    titleCards.push({
      id: card.id,
      at: card.at,
      text: card.text,
      out_start: t,
      out_end: t + card.dur,
    });
    t += card.dur;
  }

  const units: PlaybackUnit[] = [];
  const lines: (PlaybackLine & { text: string; unit: PlaybackUnit })[] = [];
  for (const clip of doc.clips) {
    const base = movingLen(clip) + clip.freeze_s;
    const clipLines = doc.lines
      .filter((l) => l.clip_id === clip.id)
      .map((l) => ({ line: l, audio: input.audioOf(l) }))
      .map((x) => ({ ...x, dur: lineDur(x.line, x.audio, doc.voice.voice_id) }))
      .sort((a, b) => a.line.offset - b.line.offset);
    // The one timing rule (§7): AI narration longer than its clip holds the clip's last frame.
    const speechEnd = Math.max(0, ...clipLines.map((x) => x.line.offset + x.dur));
    const hold = ai ? Math.max(0, speechEnd - base) : 0;
    const unit: PlaybackUnit = {
      clip_id: clip.id,
      src: [clip.src[0], clip.src[1]],
      speed: clip.speed,
      freeze_s: clip.freeze_s,
      hold_s: round3(hold),
      out_start: round3(t),
      out_end: round3(t + base + hold),
    };
    units.push(unit);
    for (const x of clipLines) {
      lines.push({
        line_id: x.line.id,
        out_start: round3(t + x.line.offset),
        audio_url: x.audio?.status === "ready" ? (x.audio.url ?? null) : null,
        dur: x.dur,
        text: x.line.text,
        unit,
      });
    }
    t += base + hold;
  }
  for (const card of doc.effects.title_cards.filter((c) => c.at === "end")) {
    titleCards.push({
      id: card.id,
      at: card.at,
      text: card.text,
      out_start: round3(t),
      out_end: round3(t + card.dur),
    });
    t += card.dur;
  }

  const { target_lufs, max_gain_db } = EFFECT_MODEL.loudness;
  const correction =
    doc.audio.normalize && input.loudnessLufs != null
      ? Math.max(-max_gain_db, Math.min(max_gain_db, target_lufs - input.loudnessLufs))
      : 0;
  return {
    audio: {
      source_gain: 10 ** ((doc.audio.source_gain_db + correction) / 20),
      narration_gain: 10 ** (doc.audio.narration_gain_db / 20),
    },
    mezz_url: input.mezzUrl,
    duration: round3(t),
    units,
    lines: lines.map(({ line_id, out_start, audio_url, dur }) => ({
      line_id,
      out_start,
      audio_url,
      dur,
    })),
    captions: doc.captions.enabled ? buildCaptions(doc, input, units, lines) : [],
    effects: {
      zooms: mapZooms(doc, units),
      crop: doc.effects.crop,
      blurs: doc.effects.blurs.flatMap(({ src, ...blur }) =>
        units.flatMap((unit) => {
          const a = Math.max(src[0], unit.src[0]);
          const b = Math.min(src[1], unit.src[1]);
          return b > a
            ? [{ ...blur, out_start: round3(outOf(unit, a)), out_end: round3(outOf(unit, b)) }]
            : [];
        }),
      ),
      cursor: { ...doc.effects.cursor },
      background: { ...doc.effects.background },
      title_cards: titleCards,
      clicks: mapClicks(input.clicks, units),
      model: EFFECT_MODEL,
    },
  };
}

function buildCaptions(
  doc: Doc,
  input: PlanInput,
  units: PlaybackUnit[],
  lines: (PlaybackLine & { text: string; unit: PlaybackUnit })[],
): PlaybackCaption[] {
  const mode = doc.voice.mode;
  if (mode === "ai") {
    // Line texts, timed by line audio (or its estimate while pending).
    return lines.map((l) => ({
      out_start: l.out_start,
      out_end: round3(l.out_start + (l.dur ?? 0)),
      text: l.text,
    }));
  }
  if (mode === "none") {
    // Line texts at reading speed, ending no later than the next line or the clip end.
    const sorted = [...lines].sort((a, b) => a.out_start - b.out_start);
    return sorted.map((l, i) => {
      const next = sorted[i + 1]?.out_start ?? Infinity;
      const end = Math.min(l.out_start + wordCount(l.text) / READING_WPS, next, l.unit.out_end);
      return { out_start: l.out_start, out_end: round3(Math.max(end, l.out_start)), text: l.text };
    });
  }
  // original: the words actually spoken under kept clips, grouped at utterance boundaries.
  const captions: PlaybackCaption[] = [];
  for (const u of units) {
    const [s0, s1] = u.src;
    for (const utt of input.utterances) {
      const words = input.words.filter(
        (w) => w.start >= s0 && w.start < s1 && w.start >= utt.start && w.start <= utt.end,
      );
      if (!words.length) continue;
      const first = words[0]!;
      const last = words[words.length - 1]!;
      captions.push({
        out_start: round3(outOf(u, first.start)),
        out_end: round3(outOf(u, Math.min(last.end, s1))),
        text: words.map((w) => w.w).join(" "),
      });
    }
  }
  return captions.sort((a, b) => a.out_start - b.out_start);
}

/** Zooms map through the unit that shows most of their span (clipped to its moving part). */
function mapZooms(doc: Doc, units: PlaybackUnit[]): PlaybackZoom[] {
  const out: PlaybackZoom[] = [];
  for (const z of doc.effects.zooms) {
    let best: { u: PlaybackUnit; a: number; b: number } | null = null;
    for (const u of units) {
      const a = Math.max(z.src[0], u.src[0]);
      const b = Math.min(z.src[1], u.src[1]);
      if (b > a && (!best || b - a > best.b - best.a)) best = { u, a, b };
    }
    if (!best) continue; // its source is not kept
    out.push({
      id: z.id,
      out_start: round3(outOf(best.u, best.a)),
      out_end: round3(outOf(best.u, best.b)),
      x: z.x,
      y: z.y,
      scale: z.scale,
      ease_s: z.ease_s,
    });
  }
  return out.sort((a, b) => a.out_start - b.out_start);
}

function mapClicks(clicks: IndexClick[], units: PlaybackUnit[]): PlaybackClick[] {
  const out: PlaybackClick[] = [];
  for (const c of clicks) {
    const u = units.find((x) => c.t >= x.src[0] && c.t < x.src[1]);
    if (!u) continue;
    out.push({
      out_t: round3(outOf(u, c.t)),
      x: c.x,
      y: c.y,
      source: c.source as PlaybackClick["source"],
    });
  }
  return out.sort((a, b) => a.out_t - b.out_t);
}

export function mediaView(
  source: {
    duration: number;
    w: number;
    h: number;
    poster_url: string | null;
    loudness_lufs?: number | null;
  },
  audios: (LineAudio | null)[],
): MediaView {
  const count = (s: LineAudio["status"]) => audios.filter((a) => a?.status === s).length;
  return {
    source: { loudness_lufs: null, ...source },
    voice: {
      lines_ready: count("ready"),
      lines_pending: count("pending"),
      lines_failed: count("failed"),
    },
  };
}
