import type { ChatView, ItemKind, Mention, OpOut } from "@/api/types";

/** m:ss for source/output seconds (local: the chat feature does not import the editor's math). */
export function formatSeconds(s: number): string {
  const total = Math.max(0, Math.round(s * 10) / 10);
  const m = Math.floor(total / 60);
  const sec = total - m * 60;
  const whole = Number.isInteger(sec);
  return `${m}:${(whole ? sec.toFixed(0) : sec.toFixed(1)).padStart(whole ? 2 : 4, "0")}`;
}

/** The draft item an op touches, when it names an existing one (new items have no id yet). */
export function opMention(op: OpOut): Mention | null {
  switch (op.op) {
    case "clip.trim":
    case "clip.split":
    case "clip.delete":
    case "clip.move":
    case "clip.speed":
    case "clip.rename":
      return { kind: "clip", id: op.clip_id };
    case "line.set":
    case "line.move":
    case "line.delete":
      return { kind: "line", id: op.line_id };
    case "zoom.upsert":
      return op.id ? { kind: "zoom", id: op.id } : null;
    case "zoom.delete":
      return { kind: "zoom", id: op.id };
    case "blur.upsert":
      return op.id ? { kind: "blur", id: op.id } : null;
    case "title.upsert":
      return op.id ? { kind: "title", id: op.id } : null;
    default:
      return null;
  }
}

/** Decibels with a real minus sign: "−3 dB", "+2 dB", "0 dB". */
export function formatDb(db: number): string {
  const v = Math.round(db * 10) / 10;
  return `${v < 0 ? "\u2212" : v > 0 ? "+" : ""}${Math.abs(v)} dB`;
}

const span = (src: readonly [number, number]) =>
  `${formatSeconds(src[0])}–${formatSeconds(src[1])}`;

const DEFAULT_EASE_S = 0.4;

const quote = (t: string) => `“${t.length > 48 ? `${t.slice(0, 48)}…` : t}”`;

/** One readable line per op. `name` labels an existing item (e.g. "Clip 3 · Members page"). */
export function describeOp(op: OpOut, name: (m: Mention) => string): string {
  const target = opMention(op);
  const who = target ? name(target) : "";
  switch (op.op) {
    case "clip.trim": {
      const parts = [
        op.start !== null ? `start ${formatSeconds(op.start)}` : null,
        op.end !== null ? `end ${formatSeconds(op.end)}` : null,
      ].filter(Boolean);
      return `Trimmed ${who}${parts.length ? ` (${parts.join(", ")})` : ""}`;
    }
    case "clip.split":
      return `Split ${who} at ${formatSeconds(op.at)}`;
    case "clip.delete":
      return `Removed ${who}`;
    case "clip.move":
      return `Moved ${who} to position ${op.index + 1}`;
    case "clip.speed":
      return `Set ${who} to ${op.speed}×${op.freeze_s ? `, hold ${op.freeze_s}s` : ""}`;
    case "clip.add":
      return `Added ${formatSeconds(op.src[0])}–${formatSeconds(op.src[1])} back as clip ${op.index + 1}`;
    case "line.set":
      return `Rewrote ${who}: ${quote(op.text)}`;
    case "line.add":
      return `Added a line: ${quote(op.text)}`;
    case "line.move":
      return `Moved ${who}`;
    case "line.delete":
      return `Deleted ${who}`;
    case "voice.set":
      return op.mode === "ai"
        ? `Voice: AI${op.voice_id ? ` (${op.voice_id})` : ""}`
        : op.mode === "original"
          ? "Voice: original audio"
          : "Voice: none";
    case "captions.set": {
      const parts = [
        op.enabled === null ? null : op.enabled ? "on" : "off",
        op.style,
        op.position,
      ].filter(Boolean);
      return `Captions${parts.length ? `: ${parts.join(", ")}` : ""}`;
    }
    case "clip.rename":
      return op.label ? `Renamed ${who} to ${quote(op.label)}` : `Cleared the name of ${who}`;
    case "audio.set": {
      const parts = [
        op.narration_gain_db !== null
          ? `narration volume to ${formatDb(op.narration_gain_db)}`
          : null,
        op.source_gain_db !== null ? `recording volume to ${formatDb(op.source_gain_db)}` : null,
        op.normalize !== null ? `loudness normalization ${op.normalize ? "on" : "off"}` : null,
      ].filter(Boolean);
      return parts.length ? `Set ${parts.join(", ")}` : "Audio: unchanged";
    }
    case "zoom.upsert": {
      const ease = op.ease_s !== DEFAULT_EASE_S ? `, ease ${op.ease_s} s` : "";
      return `${op.id ? `Changed ${who}` : "Added a zoom"} at ${span(op.src)} (${op.scale}×${ease})`;
    }
    case "zoom.delete":
      return `Removed ${who}`;
    case "blur.upsert":
      return `${op.id ? `Changed ${who}` : "Added a blur box"} at ${span(op.src)}`;
    case "blur.delete":
      return "Removed a blur box";
    case "crop.set":
      return op.rect ? "Cropped the frame" : "Removed the crop";
    case "style.set": {
      const parts = [op.cursor ? "cursor" : null, op.background ? "background" : null].filter(
        Boolean,
      );
      return `Style: ${parts.length ? parts.join(" and ") : "updated"}`;
    }
    case "title.upsert":
      return `${op.id ? "Changed" : "Added"} the ${op.at === "start" ? "intro" : "outro"} title: ${quote(op.text)}`;
    case "title.delete":
      return "Removed a title card";
  }
}

const KIND_PLURAL: Record<ItemKind, string> = {
  clip: "clips",
  line: "lines",
  zoom: "zooms",
  title: "titles",
  blur: "blur boxes",
};

/** The default context chip for a user message: "at 0:12 · Clip 3 selected". */
export function describeChatView(view: ChatView, name: (m: Mention) => string): string {
  const parts = [`at ${formatSeconds(view.playhead_out_t)}`];
  const sel = view.selection;
  if (sel && "range" in sel) parts.push(`${span(sel.range)} selected`);
  else if (sel && sel.ids.length) {
    const what =
      sel.ids.length <= 2
        ? sel.ids.map((id) => name({ kind: sel.kind, id })).join(", ")
        : `${sel.ids.length} ${KIND_PLURAL[sel.kind]}`;
    parts.push(`${what} selected`);
  }
  return parts.join(" · ");
}
