import type {
  Blur,
  Clip,
  CropRect,
  EditDocView,
  LineView,
  Op,
  PlaybackPlan,
  PlaybackUnit,
  Rect,
  VoiceCatalog,
  Zoom,
} from "@/api/types";
import { sourceAt } from "../state/plan-math";

/** Pure helpers behind the left panels. Only mechanical limits live here (design §9). */

export const MAX_LINE_CHARS = 500;
export const MAX_CLIP_LABEL = 80;
/** Source gaps shorter than this are frame-level slack between clips, not something cut. */
export const MIN_GAP_S = 0.3;
export const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4] as const;
export const FREEZE_RANGE = { min: 0, max: 5 } as const;
export const ZOOM_SCALE = { min: 1, max: 4 } as const;
export const TITLE_DUR = { min: 0.5, max: 6 } as const;
export const PADDING_RANGE = { min: 0, max: 0.25 } as const;
export const RADIUS_RANGE = { min: 0, max: 48 } as const;
export const EASE_RANGE = { min: 0.1, max: 1 } as const;
export const GAIN_DB = { min: -20, max: 10 } as const;
export const BLUR_STRENGTH = { min: 0.2, max: 1 } as const;
/** The contract's default strength for a new blur (contracts/editdoc.py Blur.strength). */
export const NEW_BLUR_STRENGTH = 0.6;
/** Smallest blur side and smallest crop side, as fractions of the frame (contract bounds). */
export const MIN_BLUR_SIDE = 0.01;
export const MIN_CROP_SIDE = 0.2;
/** Length of a zoom added at the playhead, in source seconds. */
export const NEW_ZOOM_S = 2.5;
/** Length of a blur added at the playhead, in source seconds. */
export const NEW_BLUR_S = 2;
/** Where a new blur box starts: a centred box the user then moves and sizes. */
export const NEW_BLUR_RECT: Rect = { x: 0.35, y: 0.4, w: 0.3, h: 0.2 };

export const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const round = (v: number, step = 0.01) => Math.round(v / step) * step;
const fix = (v: number) => Number(v.toFixed(2));
/** Rect fractions to 4 places, so percent edits do not carry float noise. */
const fix4 = (v: number) => Number(v.toFixed(4));

export function wordCount(text: string): number {
  return text.trim() ? text.trim().split(/\s+/).length : 0;
}

/** Output length of a clip: its source span at speed, plus its freeze. */
export function clipOutLength(clip: Pick<Clip, "src" | "speed" | "freeze_s">): number {
  return (clip.src[1] - clip.src[0]) / clip.speed + clip.freeze_s;
}

/** Words per second measured for the doc's voice (GET /voices), or null while the catalog loads. */
export function voiceWps(catalog: VoiceCatalog | undefined, voiceId: string): number | null {
  const wps = catalog?.voices.find((v) => v.id === voiceId)?.wps;
  return wps && wps > 0 ? wps : null;
}

/**
 * Line duration: real audio when ready, else the plan's duration, else words ÷ the voice's measured
 * words per second. Null when none of these is known yet.
 */
export function lineDuration(
  line: LineView,
  plan: PlaybackPlan,
  wps: number | null,
): number | null {
  if (line.audio?.status === "ready" && line.audio.dur != null) return line.audio.dur;
  const planned = plan.lines.find((l) => l.line_id === line.id)?.dur;
  if (planned != null) return planned;
  return wps ? wordCount(line.text) / wps : null;
}

export type LineGroup = {
  clip: Clip;
  /** 1-based position in the output. */
  n: number;
  unit: PlaybackUnit | null;
  lines: LineView[];
};

/** Lines grouped under their clip, clips in output order, lines by offset. */
export function groupLines(doc: EditDocView, plan: PlaybackPlan): LineGroup[] {
  return doc.clips.map((clip, i) => ({
    clip,
    n: i + 1,
    unit: plan.units.find((u) => u.clip_id === clip.id) ?? null,
    lines: doc.lines.filter((l) => l.clip_id === clip.id).sort((a, b) => a.offset - b.offset),
  }));
}

/**
 * Offset for a new line: after the last line's estimated end, kept inside the clip. With no
 * estimate yet (voice catalog loading) it goes at the last line's offset.
 */
export function nextLineOffset(group: LineGroup, plan: PlaybackPlan, wps: number | null): number {
  const last = group.lines[group.lines.length - 1];
  if (!last) return 0;
  const end = last.offset + (lineDuration(last, plan, wps) ?? 0);
  return fix(clamp(round(end, 0.1), 0, clipOutLength(group.clip)));
}

/** Source spans in [0, duration] that no clip covers, ignoring slivers under MIN_GAP_S. */
export function sourceGaps(clips: Pick<Clip, "src">[], duration: number): [number, number][] {
  const spans = clips.map((c) => c.src).sort((a, b) => a[0] - b[0]);
  const gaps: [number, number][] = [];
  let cursor = 0;
  for (const [s, e] of spans) {
    if (s - cursor >= MIN_GAP_S) gaps.push([fix(cursor), fix(s)]);
    cursor = Math.max(cursor, e);
  }
  if (duration - cursor >= MIN_GAP_S) gaps.push([fix(cursor), fix(duration)]);
  return gaps;
}

/**
 * Where a re-added gap goes in the output: right after the clip that precedes it in the source,
 * else right before the clip that follows it, so the gap rejoins its neighbours.
 */
export function addBackIndex(clips: Pick<Clip, "src">[], gap: [number, number]): number {
  let before = -1;
  clips.forEach((c, i) => {
    if (c.src[1] <= gap[0] + 1e-6 && (before === -1 || c.src[1] > clips[before]!.src[1]))
      before = i;
  });
  if (before !== -1) return before + 1;
  let after = -1;
  clips.forEach((c, i) => {
    if (c.src[0] >= gap[1] - 1e-6 && (after === -1 || c.src[0] < clips[after]!.src[0])) after = i;
  });
  return after === -1 ? clips.length : after;
}

/** Name shown for a clip: its label, or "Clip N" when it has none. */
export function clipName(clip: Pick<Clip, "label">, n: number): string {
  return clip.label.trim() || `Clip ${n}`;
}

export type ZoomAtPlayhead = { ok: true; op: Op } | { ok: false; reason: string };

/**
 * A zoom.upsert for ~NEW_ZOOM_S source seconds around the source second under output time `t`,
 * centred on the nearest captured click in that span (else the frame centre), trimmed so it does
 * not overlap existing zooms (a mechanical rule, §9).
 */
export function zoomAtPlayhead(
  plan: PlaybackPlan,
  zooms: Zoom[],
  duration: number,
  t: number,
  easeS: number,
): ZoomAtPlayhead {
  const at = sourceAt(plan, t);
  if (at.kind !== "unit") return { ok: false, reason: "Move the playhead onto a clip first." };
  const s = at.src;
  let lo = s - NEW_ZOOM_S / 2;
  let hi = s + NEW_ZOOM_S / 2;
  if (lo < 0) [lo, hi] = [0, Math.min(duration, NEW_ZOOM_S)];
  if (hi > duration) [lo, hi] = [Math.max(0, duration - NEW_ZOOM_S), duration];
  for (const z of zooms) {
    if (z.src[1] <= lo || z.src[0] >= hi) continue;
    if (z.src[0] <= s && z.src[1] >= s) {
      return { ok: false, reason: "A zoom already covers this moment." };
    }
    if (z.src[1] <= s) lo = Math.max(lo, z.src[1]);
    else hi = Math.min(hi, z.src[0]);
  }
  if (hi - lo < 0.5) return { ok: false, reason: "Not enough room between the zooms here." };

  let x = 0.5;
  let y = 0.5;
  let best = Infinity;
  for (const click of plan.effects.clicks) {
    const p = sourceAt(plan, click.out_t);
    if (p.kind !== "unit" || p.src < lo || p.src > hi) continue;
    const d = Math.abs(p.src - s);
    if (d < best) [best, x, y] = [d, click.x, click.y];
  }
  return {
    ok: true,
    op: { op: "zoom.upsert", id: null, src: [fix(lo), fix(hi)], x, y, scale: 2, ease_s: easeS },
  };
}

/** True when any click in output range [a, b] was detected from the video (design §12). */
export function hasDetectedClick(plan: PlaybackPlan, a: number, b: number): boolean {
  return plan.effects.clicks.some((c) => c.source === "vision" && c.out_t >= a && c.out_t <= b);
}

export type BlurAtPlayhead =
  { ok: true; op: Extract<Op, { op: "blur.upsert" }> } | { ok: false; reason: string };

/**
 * A new blur.upsert for NEW_BLUR_S source seconds from the source second under output time `t`,
 * kept inside the clip under the playhead, with a centred default box.
 */
export function blurAtPlayhead(plan: PlaybackPlan, t: number, tempId: string): BlurAtPlayhead {
  const at = sourceAt(plan, t);
  if (at.kind !== "unit") return { ok: false, reason: "Move the playhead onto a clip first." };
  const [c0, c1] = at.unit.src;
  let lo = at.src;
  const hi = Math.min(c1, lo + NEW_BLUR_S);
  if (hi - lo < NEW_BLUR_S) lo = Math.max(c0, hi - NEW_BLUR_S);
  if (hi - lo < 0.1) return { ok: false, reason: "This clip is too short for a blur." };
  return {
    ok: true,
    op: {
      op: "blur.upsert",
      id: null,
      temp_id: tempId,
      src: [fix(lo), fix(hi)],
      rect: { ...NEW_BLUR_RECT },
      strength: NEW_BLUR_STRENGTH,
    },
  };
}

/**
 * Output time where a blur first shows: from the plan, else mapped through the clip that holds its
 * start. Null when no clip shows it.
 */
export function blurOutStart(plan: PlaybackPlan, blur: Pick<Blur, "id" | "src">): number | null {
  const shown = plan.effects.blurs.filter((b) => b.id === blur.id);
  if (shown.length) return Math.min(...shown.map((b) => b.out_start));
  const u = plan.units.find((x) => blur.src[0] >= x.src[0] && blur.src[0] < x.src[1]);
  return u ? u.out_start + (blur.src[0] - u.src[0]) / u.speed : null;
}

/** Output range [first start, last end] a blur shows in, or null when it is in no clip. */
export function blurOutRange(plan: PlaybackPlan, id: string): [number, number] | null {
  const shown = plan.effects.blurs.filter((b) => b.id === id);
  if (!shown.length) return null;
  return [Math.min(...shown.map((b) => b.out_start)), Math.max(...shown.map((b) => b.out_end))];
}

export type RectField = "x" | "y" | "w" | "h";

/**
 * A blur rect with one field set (a fraction 0..1), kept inside the frame: x/y are limited by the
 * current size, w/h by the current position, and sides stay at least MIN_BLUR_SIDE.
 */
export function setRectField(rect: Rect, field: RectField, v: number): Rect {
  const next = { ...rect };
  if (field === "x") next.x = clamp(v, 0, 1 - rect.w);
  if (field === "y") next.y = clamp(v, 0, 1 - rect.h);
  if (field === "w") next.w = clamp(v, MIN_BLUR_SIDE, 1 - rect.x);
  if (field === "h") next.h = clamp(v, MIN_BLUR_SIDE, 1 - rect.y);
  return { x: fix4(next.x), y: fix4(next.y), w: fix4(next.w), h: fix4(next.h) };
}

export type Side = "top" | "right" | "bottom" | "left";
export type Insets = Record<Side, number>;

/** How far each edge of a crop rect sits in from the frame edge, as fractions. */
export function cropInsets(rect: CropRect | null): Insets {
  if (!rect) return { top: 0, right: 0, bottom: 0, left: 0 };
  return {
    top: fix4(rect.y),
    left: fix4(rect.x),
    right: fix4(1 - rect.x - rect.w),
    bottom: fix4(1 - rect.y - rect.h),
  };
}

/**
 * The crop rect with one inset changed, limited so the visible part keeps at least MIN_CROP_SIDE of
 * the frame on each axis (the opposite inset is left as it is).
 */
export function setCropInset(rect: CropRect | null, side: Side, v: number): CropRect {
  const ins = cropInsets(rect);
  const opposite: Record<Side, Side> = {
    top: "bottom",
    bottom: "top",
    left: "right",
    right: "left",
  };
  ins[side] = clamp(v, 0, 1 - MIN_CROP_SIDE - ins[opposite[side]]);
  return {
    x: fix4(ins.left),
    y: fix4(ins.top),
    w: fix4(1 - ins.left - ins.right),
    h: fix4(1 - ins.top - ins.bottom),
  };
}
