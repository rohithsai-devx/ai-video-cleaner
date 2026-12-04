import type { Clip, EditDocView, Mention, Op, PlaybackPlan, PlaybackUnit } from "@/api/types";
import type { Selection } from "../state/editor-store";
import { movingLength, sourceAt, sourceSpans } from "../state/plan-math";

/** Pure timeline logic: scale, ticks, block layout, split eligibility and drag → op conversion. */

/** Timeline zoom steps, as multiples of "whole timeline fits the width". */
export const SCALE_STEPS = [1, 1.5, 2, 3, 4, 6, 8, 12, 16] as const;

/** Pixels per output second so the whole timeline fits `width` at scale step 1. */
export function fitPps(width: number, duration: number): number {
  return Math.max(width, 1) / Math.max(duration, 1);
}

/** Output time under `x` px (from the start of the tracks), clamped to [0, duration]. */
export function pxToTime(x: number, pps: number, duration: number): number {
  return Math.min(Math.max(x / pps, 0), Math.max(duration, 0));
}

const TICK_STEPS = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600];

/** Ruler ticks: labelled majors at least ~70 px apart, unlabelled minors in between. */
export function ticks(duration: number, pps: number): { t: number; major: boolean }[] {
  const major = TICK_STEPS.find((s) => s * pps >= 70) ?? TICK_STEPS[TICK_STEPS.length - 1]!;
  const minor = major / 5;
  const step = minor * pps >= 10 ? minor : major;
  const out: { t: number; major: boolean }[] = [];
  const n = Math.floor(duration / step + 1e-9);
  for (let i = 0; i <= n; i++) {
    const t = Math.round(i * step * 1000) / 1000;
    out.push({ t, major: Math.abs(t / major - Math.round(t / major)) < 1e-6 });
  }
  return out;
}

export type VideoBlock = {
  id: string;
  index: number;
  label: string;
  start: number;
  end: number;
  /** Output time where the source stops moving (freeze + hold follow). */
  movingEnd: number;
  heldS: number;
};

export function videoBlocks(plan: PlaybackPlan, doc: EditDocView): VideoBlock[] {
  const labels = new Map(doc.clips.map((c) => [c.id, c.label]));
  return plan.units.map((u, i) => ({
    id: u.clip_id,
    index: i,
    label: `${i + 1} · ${labels.get(u.clip_id) || "Clip"}`,
    start: u.out_start,
    end: u.out_end,
    movingEnd: u.out_start + movingLength(u),
    heldS: u.freeze_s + u.hold_s,
  }));
}

export type VoiceBlock = {
  id: string;
  start: number;
  end: number;
  text: string;
  status: "pending" | "ready" | "failed" | "none";
};

/** Reading-time estimate for a line with no duration yet (words ÷ 2.5 per second, §7). */
function estimateDur(text: string): number {
  const words = text.trim().split(/\s+/).filter(Boolean).length;
  return Math.max(0.5, words / 2.5);
}

export function voiceBlocks(plan: PlaybackPlan, doc: EditDocView): VoiceBlock[] {
  const lines = new Map(doc.lines.map((l) => [l.id, l]));
  return plan.lines.map((pl) => {
    const line = lines.get(pl.line_id);
    const text = line?.text ?? "";
    const dur = pl.dur ?? line?.audio?.dur ?? estimateDur(text);
    return {
      id: pl.line_id,
      start: pl.out_start,
      end: pl.out_start + dur,
      text,
      status: line?.audio?.status ?? "none",
    };
  });
}

export type EffectBlock = {
  kind: "zoom" | "blur" | "title";
  id: string;
  start: number;
  end: number;
  label: string;
};

export function effectBlocks(plan: PlaybackPlan): EffectBlock[] {
  const zooms: EffectBlock[] = plan.effects.zooms.map((z) => ({
    kind: "zoom",
    id: z.id,
    start: z.out_start,
    end: z.out_end,
    label: `Zoom ${Math.round(z.scale * 10) / 10}×`,
  }));
  const titles: EffectBlock[] = plan.effects.title_cards.map((c) => ({
    kind: "title",
    id: c.id,
    start: c.out_start,
    end: c.out_end,
    label: `Title · ${c.text}`,
  }));
  const blurs: EffectBlock[] = plan.effects.blurs.map((b) => ({
    kind: "blur",
    id: b.id,
    start: b.out_start,
    end: b.out_end,
    label: "Blur",
  }));
  return [...titles, ...zooms, ...blurs].sort((a, b) => a.start - b.start);
}

/** Where a split at the playhead would cut, or null when the playhead is not inside a clip's moving part. */
export function splitTarget(plan: PlaybackPlan, t: number): { clipId: string; at: number } | null {
  const p = sourceAt(plan, t);
  if (p.kind !== "unit" || !p.moving) return null;
  const at = Math.round(p.src * 1000) / 1000;
  const MIN = 0.05; // a mechanical guard against zero-length halves
  if (at - p.unit.src[0] < MIN || p.unit.src[1] - at < MIN) return null;
  return { clipId: p.unit.clip_id, at };
}

/** The delete op for the current selection, or null when nothing deletable is selected. */
export function deleteOp(selection: Selection): Op | null {
  if (!selection) return null;
  switch (selection.kind) {
    case "clip":
      return { op: "clip.delete", clip_id: selection.id };
    case "line":
      return { op: "line.delete", line_id: selection.id };
    case "zoom":
      return { op: "zoom.delete", id: selection.id };
    case "title":
      return { op: "title.delete", id: selection.id };
    default:
      return null;
  }
}

/** Output time where a selected item starts (for seeking), or null. */
export function selectionStart(plan: PlaybackPlan, selection: Selection): number | null {
  if (!selection) return null;
  switch (selection.kind) {
    case "range":
      return Math.min(...selection.out);
    case "clip":
      return plan.units.find((u) => u.clip_id === selection.id)?.out_start ?? null;
    case "line":
      return plan.lines.find((l) => l.line_id === selection.id)?.out_start ?? null;
    case "zoom":
      return plan.effects.zooms.find((z) => z.id === selection.id)?.out_start ?? null;
    case "blur":
      return plan.effects.blurs.find((b) => b.id === selection.id)?.out_start ?? null;
    case "title":
      return plan.effects.title_cards.find((c) => c.id === selection.id)?.out_start ?? null;
  }
}

/** Source-second limits for trimming `clip`: other clips' spans and the recording's ends (§9). */
export function trimBounds(
  clips: readonly Clip[],
  clipId: string,
  sourceDuration: number | null,
): [number, number] {
  const clip = clips.find((c) => c.id === clipId);
  if (!clip) return [0, sourceDuration ?? Infinity];
  let lo = 0;
  let hi = sourceDuration ?? Infinity;
  for (const c of clips) {
    if (c.id === clipId) continue;
    if (c.src[1] <= clip.src[0]) lo = Math.max(lo, c.src[1]);
    if (c.src[0] >= clip.src[1]) hi = Math.min(hi, c.src[0]);
  }
  return [lo, hi];
}

export type Edge = "start" | "end";
const MIN_CLIP_S = 0.1;

/**
 * New source span after dragging `edge` by `dxPx` at `pps`. Output seconds convert to source seconds
 * through the clip's speed; the result is clamped to `bounds` and a minimal length, nothing else.
 */
export function trimmedSpan(
  clip: Pick<Clip, "src" | "speed">,
  edge: Edge,
  dxPx: number,
  pps: number,
  bounds: [number, number],
): [number, number] {
  const dSrc = (dxPx / pps) * clip.speed;
  const r = (v: number) => Math.round(v * 1000) / 1000;
  const [s, e] = clip.src;
  if (edge === "start") return [r(Math.min(Math.max(s + dSrc, bounds[0]), e - MIN_CLIP_S)), e];
  return [s, r(Math.max(Math.min(e + dSrc, bounds[1]), s + MIN_CLIP_S))];
}

/** The clip.trim op for a finished edge drag, or null when nothing changed. */
export function trimOp(clip: Clip, edge: Edge, span: [number, number]): Op | null {
  if (edge === "start") {
    return span[0] === clip.src[0] ? null : { op: "clip.trim", clip_id: clip.id, start: span[0] };
  }
  return span[1] === clip.src[1] ? null : { op: "clip.trim", clip_id: clip.id, end: span[1] };
}

/** Index a dragged clip lands at: the number of other clips whose middle is left of its new middle. */
export function moveIndex(
  units: readonly PlaybackUnit[],
  from: number,
  dxPx: number,
  pps: number,
): number {
  const u = units[from];
  if (!u) return from;
  const mid = (u.out_start + u.out_end) / 2 + dxPx / pps;
  return units.filter((o, i) => i !== from && (o.out_start + o.out_end) / 2 < mid).length;
}

/** The clip.move op for a finished body drag, or null when the order is unchanged. */
export function moveOp(
  units: readonly PlaybackUnit[],
  from: number,
  dxPx: number,
  pps: number,
): Op | null {
  const u = units[from];
  if (!u) return null;
  const index = moveIndex(units, from, dxPx, pps);
  return index === from ? null : { op: "clip.move", clip_id: u.clip_id, index };
}

/** A range mention for output range `out`: its source spans merged into one span, or null. */
export function rangeMention(plan: PlaybackPlan, out: [number, number]): Mention | null {
  const spans = sourceSpans(plan, out[0], out[1]);
  if (!spans.length) return null;
  const start = Math.min(...spans.map((s) => s[0]));
  const end = Math.max(...spans.map((s) => s[1]));
  if (!(end > start)) return null;
  return { kind: "range", src: [Math.round(start * 1000) / 1000, Math.round(end * 1000) / 1000] };
}
