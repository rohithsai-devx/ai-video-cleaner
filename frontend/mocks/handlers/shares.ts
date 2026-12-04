import { latency, nowIso } from "../clock";
import { db } from "../db";
import { createRender } from "../renders";
import { http, notFound } from "./http";

/**
 * Share links. `url` is this origin + /s/<slug>; the public /s page is server-rendered and does not
 * work on mocks (accepted for step 2). A cleaned share queues the version's mp4_1080 render.
 */
const slug = () => Math.random().toString(36).slice(2, 10);

export const shareHandlers = [
  http.post("/videos/{video_id}/shares", async ({ params, request, response }) => {
    await latency();
    if (!db.videos.has(params.video_id)) return response.untyped(notFound("video"));
    const body = await request.json();
    const kind = body.kind ?? "raw";
    const versionId = body.version_id ?? null;
    if (kind === "cleaned") {
      if (!versionId || createRender(params.video_id, versionId, "mp4_1080").kind !== "ok") {
        return response.untyped(notFound("version"));
      }
    }
    const s = slug();
    const origin = typeof location !== "undefined" ? location.origin : "http://localhost:3000";
    const share = {
      video_id: params.video_id,
      slug: s,
      url: `${origin}/s/${s}`,
      kind,
      version_id: versionId,
      created_at: nowIso(),
    };
    db.shares.push(share);
    return response(201).json({ slug: share.slug, url: share.url, kind: share.kind });
  }),
  http.get("/videos/{video_id}/shares", async ({ params, response }) => {
    await latency();
    return response(200).json(
      db.shares
        .filter((s) => s.video_id === params.video_id)
        .map((s) => ({
          slug: s.slug,
          url: s.url,
          kind: s.kind,
          version_id: s.version_id,
          created_at: s.created_at,
        }))
        .reverse(),
    );
  }),
];
