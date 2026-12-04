import { chatBus } from "../bus";
import { latency, nowIso, uuid } from "../clock";
import { chatsOf, db } from "../db";
import { postMessage, stopTurn } from "../agent-sim";
import { sseResponse } from "../sse";
import { http, notFound } from "./http";

/** Chats, messages (agent simulator), stop, saved events and the chat SSE stream (design §10). */
export const chatHandlers = [
  http.get("/videos/{video_id}/chats", async ({ params, response }) => {
    await latency();
    if (!db.videos.has(params.video_id)) return response.untyped(notFound("video"));
    return response(200).json(
      chatsOf(params.video_id).map((c) => ({
        chat_id: c.id,
        title: c.title,
        created_at: c.created_at,
      })),
    );
  }),
  http.post("/videos/{video_id}/chats", async ({ params, response }) => {
    await latency();
    if (!db.videos.has(params.video_id)) return response.untyped(notFound("video"));
    const id = uuid();
    db.chats.set(id, {
      id,
      video_id: params.video_id,
      title: "Edit chat",
      created_at: nowIso(),
      events: [],
      nextSeq: 1,
    });
    return response(201).json({ chat_id: id });
  }),
  http.post("/chats/{chat_id}/messages", async ({ params, request, response }) => {
    await latency();
    const body = await request.json();
    const res = postMessage(params.chat_id, body);
    if (res.kind === "accepted") return response(202).json({ turn_id: res.turn_id, seq: res.seq });
    if (res.kind === "turn_running") {
      return response(409).json({
        code: "turn_running",
        message: "The agent is still working on the last message.",
        turn_id: res.turn_id,
      });
    }
    return response.untyped(notFound("chat"));
  }),
  http.post("/turns/{turn_id}/stop", async ({ params, response }) => {
    await latency();
    return stopTurn(params.turn_id)
      ? response(202).json({ turn_id: params.turn_id })
      : response.untyped(notFound("turn"));
  }),
  http.get("/chats/{chat_id}/events", async ({ params, query, response }) => {
    await latency();
    const chat = db.chats.get(params.chat_id);
    if (!chat) return response.untyped(notFound("chat"));
    const after = Number(query.get("after") ?? 0);
    return response(200).json(chat.events.filter((e) => (e.seq ?? 0) > after));
  }),
  http.get("/chats/{chat_id}/stream", ({ params, request, response }) => {
    const chat = db.chats.get(params.chat_id);
    if (!chat) return response.untyped(notFound("chat"));
    // Last-Event-ID resumes after that seq; without it every saved event is replayed (clients dedupe by seq).
    const after = Number(request.headers.get("last-event-id") ?? 0) || 0;
    const replay = chat.events
      .filter((e) => (e.seq ?? 0) > after)
      .map((event) => ({ event, id: String(event.seq) }));
    return response.untyped(
      sseResponse(request.signal, replay, (push) =>
        chatBus(chat.id).subscribe((event) =>
          push({ event, id: event.seq === null ? null : String(event.seq) }),
        ),
      ),
    );
  }),
];
