import type { PlaybackZoom } from "@/api/types";

/**
 * TypeScript port of backend/app/contracts/effects.py `zoom_amount` / `zoom_rect` / `view_rect`
 * (design §15). Golden vectors in backend/tests/fixtures/zoom_vectors.json keep the two in step
 * (zoom.test.ts).
 */

/** A part of the source frame, normalized 0..1 (x, y = top-left corner). */
export type ViewRect = { x: number; y: number; w: number; h: number };

/** The zoom fields `viewRect` needs (a PlaybackZoom has them all). */
export type ZoomSpec = Pick<PlaybackZoom, "out_start" | "out_end" | "x" | "y" | "scale" | "ease_s">;

const FULL: ViewRect = { x: 0, y: 0, w: 1, h: 1 };

function smoothstep(p: number): number {
  const q = Math.min(1, Math.max(0, p));
  return q * q * (3 - 2 * q);
}

function round6(v: number): number {
  return Number(v.toFixed(6));
}

/** 0 outside the zoom, 1 at full zoom, eased over `easeS` at each end (shorter zooms ease faster). */
export function zoomAmount(outStart: number, outEnd: number, outT: number, easeS: number): number {
  if (outT <= outStart || outT >= outEnd) return 0;
  const ramp = Math.min(easeS, (outEnd - outStart) / 2);
  if (ramp <= 0) return 1;
  return smoothstep(Math.min(outT - outStart, outEnd - outT) / ramp);
}

/**
 * Crop rect for one zoom at output time `outT`: scale grows 1 → `scale` and the center moves from
 * the frame center toward (x, y), clamped so the rect stays inside the frame.
 */
export function zoomRect(
  outStart: number,
  outEnd: number,
  x: number,
  y: number,
  scale: number,
  outT: number,
  easeS: number,
): ViewRect {
  const e = zoomAmount(outStart, outEnd, outT, easeS);
  const s = 1 + (scale - 1) * e;
  const size = 1 / s;
  const half = size / 2;
  const cx = Math.min(Math.max(0.5 + (x - 0.5) * e, half), 1 - half);
  const cy = Math.min(Math.max(0.5 + (y - 0.5) * e, half), 1 - half);
  return { x: round6(cx - half), y: round6(cy - half), w: round6(size), h: round6(size) };
}

/**
 * What the output shows at `outT`: the crop (source frame, default the whole frame) with the zoom
 * applied inside it. The zoom target is a source point, so it is first mapped into the crop's own
 * 0..1 space. The output keeps the crop's aspect.
 */
export function viewRect(crop: ViewRect | null, zoom: ZoomSpec | null, outT: number): ViewRect {
  const c = crop ?? FULL;
  if (!zoom) return { x: round6(c.x), y: round6(c.y), w: round6(c.w), h: round6(c.h) };
  const r = zoomRect(
    zoom.out_start,
    zoom.out_end,
    (zoom.x - c.x) / c.w,
    (zoom.y - c.y) / c.h,
    zoom.scale,
    outT,
    zoom.ease_s,
  );
  return {
    x: round6(c.x + r.x * c.w),
    y: round6(c.y + r.y * c.h),
    w: round6(r.w * c.w),
    h: round6(r.h * c.h),
  };
}

/** The view rect at output time `t`: the crop with whichever zoom covers `t` (zooms never overlap, §9). */
export function activeView(
  effects: { zooms: readonly ZoomSpec[]; crop: ViewRect | null },
  t: number,
): ViewRect {
  const z = effects.zooms.find((zz) => t > zz.out_start && t < zz.out_end) ?? null;
  return viewRect(effects.crop, z, t);
}

/** Where source rect `r` lands inside the output when `view` is shown, as fractions of the output. */
export function toView(r: ViewRect, view: ViewRect): ViewRect {
  return {
    x: (r.x - view.x) / view.w,
    y: (r.y - view.y) / view.h,
    w: r.w / view.w,
    h: r.h / view.h,
  };
}

/** CSS transform (with transform-origin 0 0) that shows `rect` filling the layer. */
export function cropTransform(rect: ViewRect): string {
  if (rect.w >= 1 && rect.h >= 1) return "none";
  const sx = 1 / rect.w;
  const sy = 1 / rect.h;
  return `translate(${-rect.x * sx * 100}%, ${-rect.y * sy * 100}%) scale(${sx}, ${sy})`;
}
