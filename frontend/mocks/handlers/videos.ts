import { HttpResponse } from "msw";
import type { Video } from "@/api/types";
import { videoBus } from "../bus";
import { latency, nowIso, uuid } from "../clock";
import { db, defaultPreferences } from "../db";
import { newVideo, runPipeline, setStatus } from "../pipeline";
import { sseResponse } from "../sse";
import { http, notFound } from "./http";

/**
 * Videos: create (with mock resumable upload URLs), confirm upload (then a simulated
 * uploaded → processing → drafting → ready walk), list/get/rename/delete, input events, and the
 * per-video SSE stream (video.status, draft.changed, audio.ready, render.*).
 */
const parseRange = (h: string | null) => {
  const all = /bytes \*\/(\d+)/.exec(h ?? "");
  if (all) return { query: true as const, total: Number(all[1]) };
  const m = /bytes (\d+)-(\d+)\/(\d+)/.exec(h ?? "");
  return m
    ? { query: false as const, start: Number(m[1]), end: Number(m[2]), total: Number(m[3]) }
    : null;
};

export const videoHandlers = [
  http.get("/videos", async ({ response }) => {
    await latency();
    const items = [...db.videos.values()].sort((a, b) => b.created_at.localeCompare(a.created_at));
    return response(200).json({ items, next_cursor: null });
  }),
  http.post("/videos", async ({ request, response }) => {
    await latency();
    const body = await request.json();
    const d = defaultPreferences();
    const s = body.settings;
    const settings = {
      voice: { ...d.voice, ...s?.voice },
      cleanup: { ...d.cleanup, ...s?.cleanup },
      captions: { ...d.captions, ...s?.captions },
      style: { ...d.style, ...s?.style },
    };
    const id = uuid();
    db.videos.set(
      id,
      newVideo({
        id,
        title: body.title || "Untitled recording",
        intent: body.intent ?? null,
        settings,
        capture_surface: body.capture_surface ?? null,
      }),
    );
    return response(201).json({
      video_id: id,
      upload_url: `/mock-upload/${id}/raw`,
      poster_upload_url: `/mock-upload/${id}/poster`,
    });
  }),
  // GCS-style resumable upload: 308 with Range for a partial chunk, 200 on the final one.
  http.untyped.put("/mock-upload/:id/:kind", async ({ params, request }) => {
    await latency();
    const key = `${String(params.id)}/${String(params.kind)}`;
    const row = db.uploads.get(key) ?? { received: 0, complete: false };
    db.uploads.set(key, row);
    const range = parseRange(request.headers.get("content-range"));
    if (!range) return new HttpResponse("missing Content-Range", { status: 400 });
    if (!range.query) {
      await request.arrayBuffer();
      if (range.start <= row.received) row.received = Math.max(row.received, range.end + 1);
      if (row.received >= range.total) row.complete = true;
    }
    if (row.complete) return new HttpResponse(null, { status: 200 });
    const headers: Record<string, string> = row.received
      ? { Range: `bytes=0-${row.received - 1}` }
      : {};
    return new HttpResponse(null, { status: 308, headers });
  }),
  http.post("/videos/{video_id}/uploaded", async ({ params, request, response }) => {
    await latency();
    const video = db.videos.get(params.video_id);
    if (!video) return response.untyped(notFound("video"));
    const body = await request.json().catch(() => null);
    const updated: Video = {
      ...video,
      status: "uploaded",
      duration_s: body?.duration_s ?? video.duration_s,
      width: body?.width ?? video.width,
      height: body?.height ?? video.height,
      fps: body?.fps ?? video.fps,
      updated_at: nowIso(),
    };
    db.videos.set(video.id, updated);
    setStatus(video.id, "uploaded");
    runPipeline(video.id, 20_000);
    return response(200).json(updated);
  }),
  http.get("/videos/{video_id}", async ({ params, response }) => {
    await latency();
    const video = db.videos.get(params.video_id);
    return video ? response(200).json(video) : response.untyped(notFound("video"));
  }),
  http.patch("/videos/{video_id}", async ({ params, request, response }) => {
    await latency();
    const video = db.videos.get(params.video_id);
    if (!video) return response.untyped(notFound("video"));
    const { title } = await request.json();
    const updated = { ...video, title: title.trim() || video.title, updated_at: nowIso() };
    db.videos.set(video.id, updated);
    return response(200).json(updated);
  }),
  http.delete("/videos/{video_id}", async ({ params, response }) => {
    await latency();
    if (!db.videos.delete(params.video_id)) return response.untyped(notFound("video"));
    db.drafts.delete(params.video_id);
    return response(204).empty();
  }),
  http.post("/videos/{video_id}/input-events", async ({ params, response }) => {
    await latency();
    if (!db.videos.has(params.video_id)) return response.untyped(notFound("video"));
    return response(204).empty();
  }),
  http.get("/videos/{video_id}/events", ({ params, request, response }) => {
    if (!db.videos.has(params.video_id)) return response.untyped(notFound("video"));
    return response.untyped(
      sseResponse(request.signal, [], (push) =>
        videoBus(params.video_id).subscribe((event) => push({ event, id: null })),
      ),
    );
  }),
];
