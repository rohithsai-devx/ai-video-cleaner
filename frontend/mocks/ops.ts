import type { Op, OpOut } from "@/api/types";
import { cloneDoc, round3, type Doc, type Line } from "./doc";
import { validateOps } from "./validate";

/**
 * The §9 ops service: ops are validated field by field (validate.ts), then applied all-or-none with the
 * whole-doc checks: ids exist, spans inside [0, duration], clips do not overlap in source, zooms do not
 * overlap, one title card per end. Add-ops may name their new item with `temp_id`; later ops in the same
 * batch may use that name anywhere an id is expected. Every new item is reported in `created`.
 */
export type IdPrefix = "c" | "l" | "z" | "b" | "t";
export type Counters = Record<IdPrefix, number>;

export type OpsContext = {
  /** Source duration (seconds). */
  duration: number;
  /** Next free id for a prefix; must never repeat for one draft. */
  newId: (prefix: IdPrefix) => string;
};

export type Created = { temp_id: string; id: string };
export type ApplyOk = { ok: true; doc: Doc; ops: Op[]; changed: string[]; created: Created[] };
export type ApplyErr = { ok: false; index: number; message: string };

class OpError extends Error {}

const fail = (message: string): never => {
  throw new OpError(message);
};

function checkInside(name: string, [a, b]: readonly number[], duration: number): void {
  if (a! < 0 || b! > duration) fail(`${name} must be inside the recording (0 to ${duration}s)`);
  if (a! >= b!) fail(`${name} start must be before its end`);
}

const overlaps = (a: readonly number[], b: readonly number[]) => a[0]! < b[1]! && b[0]! < a[1]!;

function noClipOverlap(doc: Doc, src: readonly number[], except?: string): void {
  const other = doc.clips.find((c) => c.id !== except && overlaps(c.src, src));
  if (other) fail(`overlaps clip ${other.id} in the source`);
}

function noZoomOverlap(doc: Doc, src: readonly number[], except?: string | null): void {
  const other = doc.effects.zooms.find((z) => z.id !== except && overlaps(z.src, src));
  if (other) fail(`overlaps zoom ${other.id}`);
}

function findClip(doc: Doc, id: string) {
  return doc.clips.find((c) => c.id === id) ?? fail(`no clip ${id}`);
}
function findLine(doc: Doc, id: string): Line {
  return doc.lines.find((l) => l.id === id) ?? fail(`no line ${id}`);
}

type Step = { changed: string[]; created?: string };

/** Applies one (validated, temp-id-resolved) op to `doc` in place. */
function applyOne(doc: Doc, op: Op, ctx: OpsContext): Step {
  switch (op.op) {
    case "clip.trim": {
      const clip = findClip(doc, op.clip_id);
      const src: [number, number] = [op.start ?? clip.src[0], op.end ?? clip.src[1]];
      checkInside("trimmed clip", src, ctx.duration);
      noClipOverlap(doc, src, clip.id);
      clip.src = src;
      return { changed: [clip.id] };
    }
    case "clip.split": {
      const clip = findClip(doc, op.clip_id);
      if (!(op.at > clip.src[0] && op.at < clip.src[1])) {
        fail(`split point must be inside the clip (${clip.src[0]}-${clip.src[1]}s)`);
      }
      const id = ctx.newId("c");
      const firstLen = (op.at - clip.src[0]) / clip.speed;
      const second = { ...clip, id, src: [op.at, clip.src[1]] as [number, number] };
      clip.src = [clip.src[0], op.at];
      clip.freeze_s = 0; // the freeze stays at the end, now on the second part
      doc.clips.splice(doc.clips.indexOf(clip) + 1, 0, second);
      for (const line of doc.lines) {
        if (line.clip_id === clip.id && line.offset >= firstLen) {
          line.clip_id = id;
          line.offset = round3(line.offset - firstLen);
        }
      }
      return { changed: [clip.id, id], created: id };
    }
    case "clip.delete": {
      const clip = findClip(doc, op.clip_id);
      const removed = doc.lines.filter((l) => l.clip_id === clip.id).map((l) => l.id);
      doc.clips = doc.clips.filter((c) => c.id !== clip.id);
      doc.lines = doc.lines.filter((l) => l.clip_id !== clip.id);
      return { changed: [clip.id, ...removed] };
    }
    case "clip.move": {
      const clip = findClip(doc, op.clip_id);
      if (op.index >= doc.clips.length) fail(`index must be 0 to ${doc.clips.length - 1}`);
      doc.clips.splice(doc.clips.indexOf(clip), 1);
      doc.clips.splice(op.index, 0, clip);
      return { changed: [clip.id] };
    }
    case "clip.add": {
      checkInside("clip", op.src, ctx.duration);
      noClipOverlap(doc, op.src);
      if (op.index > doc.clips.length) fail(`index must be 0 to ${doc.clips.length}`);
      const id = ctx.newId("c");
      doc.clips.splice(op.index, 0, {
        id,
        src: [op.src[0], op.src[1]],
        speed: 1,
        freeze_s: 0,
        label: "",
      });
      return { changed: [id], created: id };
    }
    case "clip.speed": {
      const clip = findClip(doc, op.clip_id);
      clip.speed = op.speed;
      clip.freeze_s = op.freeze_s ?? 0;
      return { changed: [clip.id] };
    }
    case "clip.rename": {
      const clip = findClip(doc, op.clip_id);
      clip.label = op.label.trim();
      return { changed: [clip.id] };
    }
    case "line.set": {
      const line = findLine(doc, op.line_id);
      line.text = op.text;
      return { changed: [line.id] };
    }
    case "line.add": {
      findClip(doc, op.clip_id);
      const id = ctx.newId("l");
      doc.lines.push({ id, clip_id: op.clip_id, offset: op.offset, text: op.text });
      return { changed: [id], created: id };
    }
    case "line.move": {
      const line = findLine(doc, op.line_id);
      findClip(doc, op.clip_id);
      line.clip_id = op.clip_id;
      line.offset = op.offset;
      return { changed: [line.id] };
    }
    case "line.delete": {
      const line = findLine(doc, op.line_id);
      doc.lines = doc.lines.filter((l) => l.id !== line.id);
      return { changed: [line.id] };
    }
    case "voice.set":
      doc.voice = { mode: op.mode, voice_id: op.voice_id ?? doc.voice.voice_id };
      return { changed: ["voice"] };
    case "captions.set":
      doc.captions = {
        enabled: op.enabled ?? doc.captions.enabled,
        style: op.style ?? doc.captions.style,
        position: op.position ?? doc.captions.position,
      };
      return { changed: ["captions"] };
    case "audio.set":
      doc.audio = {
        source_gain_db: op.source_gain_db ?? doc.audio.source_gain_db,
        narration_gain_db: op.narration_gain_db ?? doc.audio.narration_gain_db,
        normalize: op.normalize ?? doc.audio.normalize,
      };
      return { changed: ["audio"] };
    case "zoom.upsert": {
      checkInside("zoom", op.src, ctx.duration);
      const existing = op.id ? doc.effects.zooms.find((z) => z.id === op.id) : undefined;
      if (op.id && !existing) fail(`no zoom ${op.id}`);
      noZoomOverlap(doc, op.src, op.id);
      const value = {
        src: [op.src[0], op.src[1]] as [number, number],
        x: op.x,
        y: op.y,
        scale: op.scale,
        ease_s: op.ease_s ?? 0.4,
      };
      if (existing) {
        Object.assign(existing, value);
        return { changed: [existing.id] };
      }
      const id = ctx.newId("z");
      doc.effects.zooms.push({ id, ...value });
      doc.effects.zooms.sort((a, b) => a.src[0] - b.src[0]);
      return { changed: [id], created: id };
    }
    case "zoom.delete": {
      if (!doc.effects.zooms.some((z) => z.id === op.id)) fail(`no zoom ${op.id}`);
      doc.effects.zooms = doc.effects.zooms.filter((z) => z.id !== op.id);
      return { changed: [op.id] };
    }
    case "blur.upsert": {
      checkInside("blur", op.src, ctx.duration);
      const existing = op.id ? doc.effects.blurs.find((b) => b.id === op.id) : undefined;
      if (op.id && !existing) fail(`no blur ${op.id}`);
      const value = {
        src: [op.src[0], op.src[1]] as [number, number],
        rect: { ...op.rect },
        strength: op.strength ?? 0.6,
      };
      if (existing) {
        Object.assign(existing, value);
        return { changed: [existing.id] };
      }
      const id = ctx.newId("b");
      doc.effects.blurs.push({ id, ...value });
      doc.effects.blurs.sort((a, b) => a.src[0] - b.src[0]);
      return { changed: [id], created: id };
    }
    case "blur.delete": {
      if (!doc.effects.blurs.some((b) => b.id === op.id)) fail(`no blur ${op.id}`);
      doc.effects.blurs = doc.effects.blurs.filter((b) => b.id !== op.id);
      return { changed: [op.id] };
    }
    case "crop.set":
      doc.effects.crop = op.rect ? { ...op.rect } : null;
      return { changed: ["crop"] };
    case "style.set": {
      const changed: string[] = [];
      if (op.cursor) {
        const c = doc.effects.cursor;
        doc.effects.cursor = {
          highlight: op.cursor.highlight ?? c.highlight,
          smooth: op.cursor.smooth ?? c.smooth,
        };
        changed.push("cursor");
      }
      if (op.background) {
        const b = op.background;
        const cur = doc.effects.background;
        doc.effects.background = {
          enabled: b.enabled ?? cur.enabled,
          fill: b.fill ?? cur.fill,
          padding: b.padding ?? cur.padding,
          radius: b.radius ?? cur.radius,
        };
        changed.push("background");
      }
      return { changed };
    }
    case "title.upsert": {
      if (!op.text.trim()) fail("text cannot be empty");
      const cards = doc.effects.title_cards;
      const existing = op.id ? cards.find((c) => c.id === op.id) : undefined;
      if (op.id && !existing) fail(`no title card ${op.id}`);
      const clash = cards.find((c) => c.at === op.at && c.id !== existing?.id);
      if (clash)
        fail(`there is already a ${op.at} title card (${clash.id}); pass its id to change it`);
      const value = { at: op.at, text: op.text, dur: op.dur ?? 2 };
      if (existing) {
        Object.assign(existing, value);
        return { changed: [existing.id] };
      }
      const id = ctx.newId("t");
      cards.push({ id, ...value });
      return { changed: [id], created: id };
    }
    case "title.delete": {
      const cards = doc.effects.title_cards;
      if (!cards.some((c) => c.id === op.id)) fail(`no title card ${op.id}`);
      doc.effects.title_cards = cards.filter((c) => c.id !== op.id);
      return { changed: [op.id] };
    }
    default: {
      const unknown: never = op;
      return fail(`unknown op ${(unknown as { op: string }).op}`);
    }
  }
}

const REF_KEYS = ["clip_id", "line_id", "id"] as const;

/** The op with every id field that names an earlier temp id replaced by the real id. */
function resolveTemps(op: Op, temps: Map<string, string>): Op {
  const out: Record<string, unknown> = { ...op };
  for (const k of REF_KEYS) {
    const v = out[k];
    if (typeof v === "string" && temps.has(v)) out[k] = temps.get(v);
  }
  // SAFETY: only id strings were swapped for other id strings.
  return out as Op;
}

const tempOf = (op: Op): string | null =>
  "temp_id" in op && typeof op.temp_id === "string" ? op.temp_id : null;

/** Validates every op, then applies all of them to a copy of `doc`, or none of them. */
export function applyOps(doc: Doc, raw: unknown[], ctx: OpsContext): ApplyOk | ApplyErr {
  const valid = validateOps(raw);
  if (!valid.ok) return valid;
  const next = cloneDoc(doc);
  const changed: string[] = [];
  const created: Created[] = [];
  const temps = new Map<string, string>();
  for (let i = 0; i < valid.ops.length; i++) {
    const op = valid.ops[i]!;
    try {
      const temp = tempOf(op);
      if (temp && temps.has(temp)) fail(`temp_id ${temp} is already used in this batch`);
      if (temp && "id" in op && op.id)
        fail("temp_id names a new item; leave it out when id is set");
      const step = applyOne(next, resolveTemps(op, temps), ctx);
      for (const id of step.changed) if (!changed.includes(id)) changed.push(id);
      if (step.created) {
        created.push({ temp_id: temp ?? `op:${i}`, id: step.created });
        if (temp) temps.set(temp, step.created);
      }
    } catch (e) {
      if (e instanceof OpError) return { ok: false, index: i, message: e.message };
      throw e;
    }
  }
  return { ok: true, doc: next, ops: valid.ops, changed, created };
}

/** The highest numeric id per prefix already in `doc`. */
export function countersFor(doc: Doc): Counters {
  const counters: Counters = { c: 0, l: 0, z: 0, b: 0, t: 0 };
  const ids = [
    ...doc.clips.map((c) => c.id),
    ...doc.lines.map((l) => l.id),
    ...doc.effects.zooms.map((z) => z.id),
    ...doc.effects.blurs.map((b) => b.id),
    ...doc.effects.title_cards.map((t) => t.id),
  ];
  for (const id of ids) {
    const m = /^([a-z])(\d+)$/.exec(id);
    const p = m?.[1] as IdPrefix | undefined;
    if (p && p in counters) counters[p] = Math.max(counters[p], Number(m![2]));
  }
  return counters;
}

/** An id generator that advances `counters` in place. */
export function idsFrom(counters: Counters): OpsContext["newId"] {
  return (prefix) => {
    counters[prefix] += 1;
    return `${prefix}${counters[prefix]}`;
  };
}

/** Per-prefix id generator continuing after the highest numeric id of that prefix already in `doc`. */
export function idCounter(doc: Doc): { next: OpsContext["newId"] } {
  return { next: idsFrom(countersFor(doc)) };
}

/** Placeholder ids for a dry run ("new:0", "new:1", ...); never touches a draft's counters. */
export function placeholderIds(): OpsContext["newId"] {
  let n = 0;
  return () => `new:${n++}`;
}

/** An op as the server reports it (draft_change events, issue fixes): every optional field present. */
export function toOpOut(op: Op): OpOut {
  const out: Record<string, unknown> = { ...op };
  const fill = (keys: string[], value: unknown = null) => {
    for (const k of keys) if (out[k] === undefined) out[k] = value;
  };
  switch (op.op) {
    case "clip.trim":
      fill(["start", "end"]);
      break;
    case "clip.split":
    case "clip.add":
    case "line.add":
      fill(["temp_id"]);
      break;
    case "clip.speed":
      fill(["freeze_s"], 0);
      break;
    case "voice.set":
      fill(["voice_id"]);
      break;
    case "captions.set":
      fill(["enabled", "style", "position"]);
      break;
    case "audio.set":
      fill(["source_gain_db", "narration_gain_db", "normalize"]);
      break;
    case "zoom.upsert":
      fill(["id", "temp_id"]);
      fill(["ease_s"], 0.4);
      break;
    case "blur.upsert":
      fill(["id", "temp_id"]);
      fill(["strength"], 0.6);
      break;
    case "title.upsert":
      fill(["id", "temp_id"]);
      fill(["dur"], 2);
      break;
    case "style.set":
      out.cursor = op.cursor ? { highlight: null, smooth: null, ...op.cursor } : null;
      out.background = op.background
        ? { enabled: null, fill: null, padding: null, radius: null, ...op.background }
        : null;
      break;
    default:
      break;
  }
  // SAFETY: every Output variant equals its Input with optional fields made required-nullable.
  return out as OpOut;
}
