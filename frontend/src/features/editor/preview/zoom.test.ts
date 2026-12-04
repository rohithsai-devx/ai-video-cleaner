// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { activeView, cropTransform, toView, viewRect, zoomRect, type ZoomSpec } from "./zoom";

type Vector = {
  zoom: { out_start: number; out_end: number; x: number; y: number; scale: number };
  out_t: number;
  rect: { x: number; y: number; w: number; h: number };
};

type Box = { x: number; y: number; w: number; h: number };
type ViewCase = { crop: Box | null; zoom: ZoomSpec | null; out_t: number; rect: Box };

const fixture = JSON.parse(
  readFileSync(
    new URL("../../../../../backend/tests/fixtures/zoom_vectors.json", import.meta.url),
    "utf8",
  ),
) as { ease_s: number; cases: Vector[]; view_cases: ViewCase[] };

describe("zoomRect golden vectors (backend/tests/fixtures/zoom_vectors.json)", () => {
  it("has cases", () => {
    expect(fixture.cases.length).toBeGreaterThan(0);
  });

  it.each(fixture.cases.map((c, i) => [i, c] as const))("case %i matches Python", (_i, c) => {
    const r = zoomRect(
      c.zoom.out_start,
      c.zoom.out_end,
      c.zoom.x,
      c.zoom.y,
      c.zoom.scale,
      c.out_t,
      fixture.ease_s,
    );
    expect(r.x).toBeCloseTo(c.rect.x, 6);
    expect(r.y).toBeCloseTo(c.rect.y, 6);
    expect(r.w).toBeCloseTo(c.rect.w, 6);
    expect(r.h).toBeCloseTo(c.rect.h, 6);
  });
});

describe("viewRect golden vectors (view_cases: crop ∘ zoom)", () => {
  it("has cases with and without a crop", () => {
    expect(fixture.view_cases.some((c) => c.crop && c.zoom)).toBe(true);
    expect(fixture.view_cases.some((c) => !c.crop)).toBe(true);
  });

  it.each(fixture.view_cases.map((c, i) => [i, c] as const))("case %i matches Python", (_i, c) => {
    const r = viewRect(c.crop, c.zoom, c.out_t);
    expect(r.x).toBeCloseTo(c.rect.x, 6);
    expect(r.y).toBeCloseTo(c.rect.y, 6);
    expect(r.w).toBeCloseTo(c.rect.w, 6);
    expect(r.h).toBeCloseTo(c.rect.h, 6);
  });
});

describe("activeView / toView / cropTransform", () => {
  const zooms = [
    { id: "z1", out_start: 10, out_end: 14, x: 0.83, y: 0.14, scale: 2.5, ease_s: 0.4 },
  ];

  it("is the full frame outside every zoom without a crop", () => {
    expect(activeView({ zooms, crop: null }, 5)).toEqual({ x: 0, y: 0, w: 1, h: 1 });
    expect(cropTransform(activeView({ zooms, crop: null }, 5))).toBe("none");
  });

  it("maps a view rect to a translate+scale with origin 0 0", () => {
    const rect = activeView({ zooms, crop: null }, 12);
    expect(rect).toEqual({ x: 0.6, y: 0, w: 0.4, h: 0.4 });
    expect(cropTransform(rect)).toBe("translate(-150%, 0%) scale(2.5, 2.5)");
  });

  it("uses each zoom's own ease_s", () => {
    const slow = [{ ...zooms[0]!, ease_s: 1.5 }];
    const fast = [{ ...zooms[0]!, ease_s: 0.1 }];
    expect(activeView({ zooms: fast, crop: null }, 10.5).w).toBeCloseTo(0.4, 6);
    expect(activeView({ zooms: slow, crop: null }, 10.5).w).toBeCloseTo(0.72, 2);
  });

  it("shows the crop outside zooms and places source rects relative to the view", () => {
    const crop = { x: 0.2, y: 0.1, w: 0.5, h: 0.8 };
    const view = activeView({ zooms, crop }, 5);
    expect(view).toEqual(crop);
    expect(cropTransform(view)).toBe("translate(-40%, -12.5%) scale(2, 1.25)");
    const placed = toView({ x: 0.45, y: 0.5, w: 0.1, h: 0.2 }, view);
    expect(placed.x).toBeCloseTo(0.5);
    expect(placed.y).toBeCloseTo(0.5);
    expect(placed.w).toBeCloseTo(0.2);
    expect(placed.h).toBeCloseTo(0.25);
  });
});
