import type { Op } from "@/api/types";
import { VOICE_IDS } from "./voice-catalog";

/**
 * The mechanical, per-field half of op validation, mirroring the closed Pydantic models in
 * backend/app/contracts/editdoc.py: unknown keys and unknown op names are refused, enums are closed,
 * numbers are bounded, rects lie inside the frame, temp ids match their pattern. Defaults are filled in
 * the way Pydantic fills them, so the ops service always sees complete ops. Whole-doc checks (ids exist,
 * spans inside the recording, overlaps) belong to ops.ts.
 */
export const MAX_T = 7200;
export const TEMP_ID = /^tmp_[A-Za-z0-9_]{1,24}$/;
const HEX = /^#[0-9a-fA-F]{6}$/;

type Field =
  | { t: "id" }
  | { t: "num"; min: number; max: number; gt?: boolean }
  | { t: "int"; min: number; max: number }
  | { t: "bool" }
  | { t: "str"; max: number; min?: number; pattern?: RegExp; what?: string }
  | { t: "enum"; values: readonly string[] }
  | { t: "span" }
  | { t: "rect"; minWH: number }
  | { t: "obj"; fields: Spec };

type Slot = Field & { req?: boolean; nullable?: boolean; def?: unknown };
type Spec = Record<string, Slot>;

const id: Slot = { t: "id", req: true };
const optId: Slot = { t: "id", nullable: true, def: null };
const tempId: Slot = {
  t: "str",
  max: 29,
  pattern: TEMP_ID,
  what: "tmp_ followed by 1-24 letters, digits or _",
  nullable: true,
  def: null,
};
const span: Slot = { t: "span", req: true };
const seconds: Slot = { t: "num", min: 0, max: MAX_T, req: true };
const unit = { t: "num", min: 0, max: 1, req: true } as const;
const text: Slot = { t: "str", max: 500, req: true };
const opt = (f: Field, def: unknown = null): Slot => ({ ...f, nullable: true, def });

const MODES = ["ai", "original", "none"] as const;
const STYLES = ["box", "bold", "minimal"] as const;
const POSITIONS = ["bottom", "top"] as const;

export const OP_SPECS: Record<Op["op"], Spec> = {
  "clip.trim": {
    clip_id: id,
    start: opt({ t: "num", min: 0, max: MAX_T }),
    end: opt({ t: "num", min: 0, max: MAX_T, gt: true }),
  },
  "clip.split": {
    clip_id: id,
    at: { t: "num", min: 0, max: MAX_T, gt: true, req: true },
    temp_id: tempId,
  },
  "clip.delete": { clip_id: id },
  "clip.move": { clip_id: id, index: { t: "int", min: 0, max: 500, req: true } },
  "clip.add": { src: span, index: { t: "int", min: 0, max: 500, req: true }, temp_id: tempId },
  "clip.speed": {
    clip_id: id,
    speed: { t: "num", min: 0.5, max: 4, req: true },
    freeze_s: { t: "num", min: 0, max: 5, def: 0 },
  },
  "clip.rename": { clip_id: id, label: { t: "str", max: 80, req: true } },
  "line.set": { line_id: id, text },
  "line.add": { clip_id: id, offset: seconds, text, temp_id: tempId },
  "line.move": { line_id: id, clip_id: id, offset: seconds },
  "line.delete": { line_id: id },
  "voice.set": {
    mode: { t: "enum", values: MODES, req: true },
    voice_id: opt({ t: "enum", values: VOICE_IDS }),
  },
  "captions.set": {
    enabled: opt({ t: "bool" }),
    style: opt({ t: "enum", values: STYLES }),
    position: opt({ t: "enum", values: POSITIONS }),
  },
  "audio.set": {
    source_gain_db: opt({ t: "num", min: -20, max: 10 }),
    narration_gain_db: opt({ t: "num", min: -20, max: 10 }),
    normalize: opt({ t: "bool" }),
  },
  "zoom.upsert": {
    id: optId,
    temp_id: tempId,
    src: span,
    x: unit,
    y: unit,
    scale: { t: "num", min: 1, max: 4, req: true },
    ease_s: { t: "num", min: 0.1, max: 1, def: 0.4 },
  },
  "zoom.delete": { id },
  "blur.upsert": {
    id: optId,
    temp_id: tempId,
    src: span,
    rect: { t: "rect", minWH: 0.01, req: true },
    strength: { t: "num", min: 0.2, max: 1, def: 0.6 },
  },
  "blur.delete": { id },
  "crop.set": { rect: { t: "rect", minWH: 0.2, req: true, nullable: true } },
  "style.set": {
    cursor: opt({
      t: "obj",
      fields: { highlight: opt({ t: "bool" }), smooth: opt({ t: "bool" }) },
    }),
    background: opt({
      t: "obj",
      fields: {
        enabled: opt({ t: "bool" }),
        fill: opt({ t: "str", max: 7, pattern: HEX, what: "a #rrggbb color" }),
        padding: opt({ t: "num", min: 0, max: 0.25 }),
        radius: opt({ t: "int", min: 0, max: 48 }),
      },
    }),
  },
  "title.upsert": {
    id: optId,
    temp_id: tempId,
    at: { t: "enum", values: ["start", "end"], req: true },
    text: { t: "str", min: 1, max: 120, req: true },
    dur: { t: "num", min: 0.5, max: 6, def: 2 },
  },
  "title.delete": { id },
};

class Invalid extends Error {}
const fail = (message: string): never => {
  throw new Invalid(message);
};

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

function num(path: string, v: unknown, min: number, max: number, gt = false): number {
  if (typeof v !== "number" || !Number.isFinite(v)) return fail(`${path} must be a number`);
  if ((gt ? v <= min : v < min) || v > max) {
    fail(
      `${path} must be ${gt ? "more than" : "between"} ${min} ${gt ? "and at most" : "and"} ${max}`,
    );
  }
  return v;
}

function value(path: string, f: Field, v: unknown): unknown {
  switch (f.t) {
    case "id":
      if (typeof v !== "string" || v.length < 1 || v.length > 64) {
        fail(`${path} must be an id of 1-64 characters`);
      }
      return v;
    case "num":
      return num(path, v, f.min, f.max, f.gt);
    case "int":
      if (!Number.isInteger(v)) fail(`${path} must be a whole number`);
      return num(path, v, f.min, f.max);
    case "bool":
      if (typeof v !== "boolean") fail(`${path} must be true or false`);
      return v;
    case "str": {
      if (typeof v !== "string") return fail(`${path} must be text`);
      if (f.pattern && !f.pattern.test(v)) fail(`${path} must be ${f.what ?? f.pattern.source}`);
      if (v.length > f.max) fail(`${path} is longer than ${f.max} characters`);
      if (f.min && v.length < f.min) fail(`${path} cannot be empty`);
      return v;
    }
    case "enum":
      if (typeof v !== "string" || !f.values.includes(v)) {
        fail(`${path} must be one of ${f.values.join(", ")}`);
      }
      return v;
    case "span": {
      if (!Array.isArray(v) || v.length !== 2) return fail(`${path} must be [start, end]`);
      const a = num(`${path}[0]`, v[0], 0, MAX_T);
      const b = num(`${path}[1]`, v[1], 0, MAX_T);
      if (a >= b) fail(`${path} start must be before its end`);
      return [a, b];
    }
    case "rect": {
      const r = object(
        path,
        { x: unit, y: unit, w: { ...unit, min: f.minWH }, h: { ...unit, min: f.minWH } },
        v,
      );
      const { x, y, w, h } = r as { x: number; y: number; w: number; h: number };
      if (x + w > 1 + 1e-9 || y + h > 1 + 1e-9) {
        fail(`${path} must lie inside the frame (x + w <= 1, y + h <= 1)`);
      }
      return r;
    }
    case "obj":
      return object(path, f.fields, v);
  }
}

function object(path: string, spec: Spec, v: unknown): Record<string, unknown> {
  if (!isObj(v)) return fail(`${path} must be an object`);
  const prefix = path ? `${path}.` : "";
  for (const key of Object.keys(v)) {
    if (key !== "op" && !(key in spec)) fail(`unknown field "${prefix}${key}"`);
  }
  const out: Record<string, unknown> = {};
  for (const [key, slot] of Object.entries(spec)) {
    const raw = v[key];
    if (raw === undefined || raw === null) {
      if (raw === null && slot.nullable) {
        out[key] = null;
        continue;
      }
      if (raw === undefined && !slot.req) {
        out[key] = slot.def ?? null;
        continue;
      }
      if (raw === undefined && slot.req) fail(`${prefix}${key} is required`);
      fail(`${prefix}${key} cannot be null`);
    }
    out[key] = value(`${prefix}${key}`, slot, raw);
  }
  return out;
}

export type ValidOps = { ok: true; ops: Op[] } | { ok: false; index: number; message: string };

/** Validates raw ops (as JSON) field by field; returns them with defaults filled, or the first failure. */
export function validateOps(raw: unknown[]): ValidOps {
  const ops: Op[] = [];
  for (let i = 0; i < raw.length; i++) {
    try {
      const r = raw[i];
      if (!isObj(r)) fail("an op must be an object");
      const name = (r as Record<string, unknown>).op;
      if (typeof name !== "string" || !(name in OP_SPECS)) fail(`unknown op "${String(name)}"`);
      const spec = OP_SPECS[name as Op["op"]];
      // SAFETY: `object` checked every field of this op's spec, so the result is that op.
      ops.push({ op: name, ...object("", spec, r) } as Op);
    } catch (e) {
      if (e instanceof Invalid) return { ok: false, index: i, message: e.message };
      throw e;
    }
  }
  return { ok: true, ops };
}
