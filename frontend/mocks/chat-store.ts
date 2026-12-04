import type { ChatEvent, ChatEventType, OpOut, Op } from "@/api/types";
import { chatBus } from "./bus";
import { nowIso } from "./clock";
import { db } from "./db";

/**
 * Chat events (design §10): saved types get the next `seq` and are kept for GET /events and stream
 * replay; live types (`phase`, `text_delta`) carry `seq: null` and go only to connected streams.
 */
export type EventOf<T extends ChatEventType> = Extract<ChatEvent, { type: T }>;
export type SavedType = Exclude<ChatEventType, "phase" | "text_delta">;
export type LiveType = "phase" | "text_delta";

export function appendSaved<T extends SavedType>(
  chatId: string,
  turnId: string | null,
  type: T,
  data: EventOf<T>["data"],
  at: string = nowIso(),
): EventOf<T> {
  const chat = db.chats.get(chatId);
  if (!chat) throw new Error(`no chat ${chatId}`);
  // SAFETY: `type` and `data` come from the same EventOf<T>, so this is that event.
  const event = {
    seq: chat.nextSeq++,
    chat_id: chatId,
    turn_id: turnId,
    at,
    type,
    data,
  } as EventOf<T>;
  chat.events.push(event);
  chatBus(chatId).emit(event);
  return event;
}

export function emitLive<T extends LiveType>(
  chatId: string,
  turnId: string | null,
  type: T,
  data: EventOf<T>["data"],
): void {
  const event = {
    seq: null,
    chat_id: chatId,
    turn_id: turnId,
    at: nowIso(),
    type,
    data,
  } as EventOf<T>;
  chatBus(chatId).emit(event);
}

/** An applied op as draft_change events report it (every optional field present, null when unset). */
export function toOpOut(op: Op): OpOut {
  const out: Record<string, unknown> = { ...op };
  const fill = (keys: string[], value: unknown = null) => {
    for (const k of keys) if (out[k] === undefined) out[k] = value;
  };
  switch (op.op) {
    case "clip.trim":
      fill(["start", "end"]);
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
    case "zoom.upsert":
      fill(["id"]);
      break;
    case "title.upsert":
      fill(["id"]);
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
