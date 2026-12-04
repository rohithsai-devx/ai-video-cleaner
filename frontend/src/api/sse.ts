import { transportFetch } from "./transport";
import type { ChatEvent, VideoEvent } from "./types";

/**
 * Server-sent events over fetch (not EventSource), so streams go through the same transport as every
 * other request and can send Last-Event-ID on reconnect. Frames: `event:`, `id:`, `data:` (JSON).
 */
export type StreamHandlers<T> = {
  onEvent: (event: T, id: string | null) => void;
  /** Connection state, for a "reconnecting" hint. */
  onState?: (state: "open" | "reconnecting" | "closed") => void;
};

export type StreamOptions = {
  /** Resume after this event id (sent as Last-Event-ID). */
  lastEventId?: string | null;
  /** Delay before reconnecting after the stream drops. */
  retryMs?: number;
};

type Frame = { id: string | null; data: string };

/** Splits an SSE text buffer into complete frames; returns the unparsed remainder. */
export function parseFrames(buffer: string): { frames: Frame[]; rest: string } {
  const frames: Frame[] = [];
  const parts = buffer.replace(/\r\n/g, "\n").split("\n\n");
  const rest = parts.pop() ?? "";
  for (const part of parts) {
    let id: string | null = null;
    const data: string[] = [];
    for (const line of part.split("\n")) {
      if (line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "id") id = value;
      else if (field === "data") data.push(value);
    }
    if (data.length) frames.push({ id, data: data.join("\n") });
  }
  return { frames, rest };
}

/** Opens a stream at an /api path; returns a function that closes it. Reconnects until closed. */
export function openStream<T>(
  path: string,
  handlers: StreamHandlers<T>,
  opts: StreamOptions = {},
): () => void {
  const controller = new AbortController();
  let lastId = opts.lastEventId ?? null;
  let closed = false;

  const run = async () => {
    while (!closed) {
      try {
        const headers: Record<string, string> = { accept: "text/event-stream" };
        if (lastId) headers["last-event-id"] = lastId;
        const base = typeof window === "undefined" ? "" : window.location.origin;
        const res = await transportFetch(`${base}/api${path}`, {
          headers,
          signal: controller.signal,
        });
        if (!res.ok || !res.body) throw new Error(`stream ${res.status}`);
        handlers.onState?.("open");
        const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += value;
          const { frames, rest } = parseFrames(buffer);
          buffer = rest;
          for (const f of frames) {
            if (f.id) lastId = f.id;
            handlers.onEvent(JSON.parse(f.data) as T, f.id);
          }
        }
      } catch {
        if (closed) break;
      }
      if (closed) break;
      handlers.onState?.("reconnecting");
      await new Promise((r) => setTimeout(r, opts.retryMs ?? 2000));
    }
    handlers.onState?.("closed");
  };
  void run();
  return () => {
    closed = true;
    controller.abort();
  };
}

export function streamChat(
  chatId: string,
  handlers: StreamHandlers<ChatEvent>,
  opts?: StreamOptions,
) {
  return openStream<ChatEvent>(`/chats/${encodeURIComponent(chatId)}/stream`, handlers, opts);
}

export function streamVideo(
  videoId: string,
  handlers: StreamHandlers<VideoEvent>,
  opts?: StreamOptions,
) {
  return openStream<VideoEvent>(`/videos/${encodeURIComponent(videoId)}/events`, handlers, opts);
}
