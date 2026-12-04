import type { MediaView, PlaybackPlan } from "@/api/types";

/** Pure per-frame decisions for the preview: what is on screen at output time `t`. */

export type Size = { w: number; h: number };

/**
 * Output aspect ratio: the crop's on the source recording (source w·crop.w : h·crop.h), the whole
 * recording's without a crop, 16:9 when the recording's size is unknown.
 */
export function aspectOf(
  media: MediaView | null,
  crop: { w: number; h: number } | null = null,
): number {
  const s = media?.source;
  const base = s && s.w > 0 && s.h > 0 ? s.w / s.h : 16 / 9;
  return crop && crop.w > 0 && crop.h > 0 ? (base * crop.w) / crop.h : base;
}

/** The largest frame of `aspect` that fits in `avail` (never negative). */
export function fitFrame(avail: Size, aspect: number): Size {
  const w = Math.max(0, avail.w);
  const h = Math.max(0, avail.h);
  if (!w || !h) return { w: 0, h: 0 };
  return w / h > aspect ? { w: h * aspect, h } : { w, h: w / aspect };
}

type TitleCard = PlaybackPlan["effects"]["title_cards"][number];
type Caption = PlaybackPlan["captions"][number];
type Click = PlaybackPlan["effects"]["clicks"][number];
type Line = PlaybackPlan["lines"][number];
type BlurSpan = PlaybackPlan["effects"]["blurs"][number];

export function activeTitle(plan: PlaybackPlan, t: number): TitleCard | null {
  return plan.effects.title_cards.find((c) => t >= c.out_start && t < c.out_end) ?? null;
}

export function activeCaption(plan: PlaybackPlan, t: number): Caption | null {
  return plan.captions.find((c) => t >= c.out_start && t < c.out_end) ?? null;
}

/** Click rings showing at `t`, with how far each has grown (0..1) over `durS`. */
export function activeClicks(
  plan: PlaybackPlan,
  t: number,
  durS: number,
): { click: Click; progress: number }[] {
  if (durS <= 0) return [];
  return plan.effects.clicks
    .filter((c) => t >= c.out_t && t < c.out_t + durS)
    .map((click) => ({ click, progress: (t - click.out_t) / durS }));
}

/** Voice lines that should be sounding at `t`, with the offset into each line's audio. */
export function activeLines(plan: PlaybackPlan, t: number): { line: Line; offset: number }[] {
  return plan.lines
    .filter((l) => l.audio_url && l.dur && t >= l.out_start && t < l.out_start + l.dur)
    .map((line) => ({ line, offset: t - line.out_start }));
}

/** Blur boxes showing at `t` (a blur that crosses a cut has one span per unit). */
export function activeBlurs(plan: PlaybackPlan, t: number): BlurSpan[] {
  return plan.effects.blurs.filter((b) => t >= b.out_start && t < b.out_end);
}

/** A 1-based number per blur id, in order of first appearance, for labels ("Blur 2"). */
export function blurNumbers(plan: PlaybackPlan): Map<string, number> {
  const out = new Map<string, number>();
  const spans = [...plan.effects.blurs].sort((a, b) => a.out_start - b.out_start);
  for (const b of spans) if (!out.has(b.id)) out.set(b.id, out.size + 1);
  return out;
}
