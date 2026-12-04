import type { PlaybackPlan, PlaybackUnit } from "@/api/types";

/** m:ss (or h:mm:ss) for a number of seconds; tenths when `tenths` is set. */
export function formatTime(seconds: number, tenths = false): string {
  const t = Math.max(0, seconds);
  const whole = Math.floor(t);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  const base = h
    ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${m}:${String(s).padStart(2, "0")}`;
  return tenths ? `${base}.${Math.floor((t - whole) * 10)}` : base;
}

/** Where output time `t` lands in the source. */
export type SourcePoint =
  | { kind: "title"; id: string; at: "start" | "end" }
  | {
      kind: "unit";
      unit: PlaybackUnit;
      index: number;
      /** Source second to show. During freeze or hold it is the clip's last frame. */
      src: number;
      /** True while playing at speed (source moving); false during freeze/hold. */
      moving: boolean;
    }
  | { kind: "end" };

/** Output length of a unit's moving part (source span at speed). */
export function movingLength(u: PlaybackUnit): number {
  return (u.src[1] - u.src[0]) / u.speed;
}

export function unitIndexAt(plan: PlaybackPlan, t: number): number {
  const units = plan.units;
  for (let i = 0; i < units.length; i++) {
    if (t < units[i]!.out_end) return t >= units[i]!.out_start ? i : -1;
  }
  return -1;
}

export function sourceAt(plan: PlaybackPlan, t: number): SourcePoint {
  for (const card of plan.effects.title_cards) {
    if (t >= card.out_start && t < card.out_end) return { kind: "title", id: card.id, at: card.at };
  }
  const index = unitIndexAt(plan, t);
  if (index === -1) return { kind: "end" };
  const unit = plan.units[index]!;
  const into = t - unit.out_start;
  const moving = into < movingLength(unit);
  const src = moving ? unit.src[0] + into * unit.speed : unit.src[1];
  return { kind: "unit", unit, index, src, moving };
}

/** Output time where a clip starts, or null if the clip is not in the plan. */
export function clipStart(plan: PlaybackPlan, clipId: string): number | null {
  return plan.units.find((u) => u.clip_id === clipId)?.out_start ?? null;
}

/** Output time for source second `src` inside clip `clipId` (clamped to the clip). */
export function outTimeOf(plan: PlaybackPlan, clipId: string, src: number): number | null {
  const u = plan.units.find((x) => x.clip_id === clipId);
  if (!u) return null;
  const s = Math.min(Math.max(src, u.src[0]), u.src[1]);
  return u.out_start + (s - u.src[0]) / u.speed;
}

/** Source span covered by an output range, as a list of per-unit source spans (for range mentions). */
export function sourceSpans(plan: PlaybackPlan, a: number, b: number): [number, number][] {
  const lo = Math.min(a, b);
  const hi = Math.max(a, b);
  const spans: [number, number][] = [];
  for (const u of plan.units) {
    const end = u.out_start + movingLength(u);
    const s = Math.max(lo, u.out_start);
    const e = Math.min(hi, end);
    if (e > s)
      spans.push([u.src[0] + (s - u.out_start) * u.speed, u.src[0] + (e - u.out_start) * u.speed]);
  }
  return spans;
}
