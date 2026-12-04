import { latency } from "../clock";
import { db } from "../db";
import { checkout, patchDraft, redo, saveVersion, undo } from "../drafts";
import { draftView, versionList, versionView } from "../views";
import { http, notFound } from "./http";

/** Draft (GET, PATCH ops, undo/redo, checkout) and versions (list, get, save). Design §9-§11. */
export const draftHandlers = [
  http.get("/videos/{video_id}/draft", async ({ params, response }) => {
    await latency();
    const view = draftView(params.video_id);
    return view ? response(200).json(view) : response.untyped(notFound("draft"));
  }),
  http.patch("/videos/{video_id}/draft", async ({ params, request, response }) => {
    await latency();
    const body = await request.json();
    const res = patchDraft(params.video_id, body.base_rev, body.ops, "user", body.dry_run);
    switch (res.kind) {
      case "ok": {
        const { rev, doc, playback, changed, created, issues, dry_run } = res;
        return response(200).json({ rev, doc, playback, changed, created, issues, dry_run });
      }
      case "stale":
        return response(409).json({
          code: res.code,
          message: res.message,
          rev: res.rev,
          conflicts: res.conflicts,
          draft: res.draft,
        });
      case "invalid":
        return response(422).json({ code: "invalid_op", index: res.index, message: res.message });
      default:
        return response.untyped(notFound("draft"));
    }
  }),
  ...(["undo", "redo"] as const).map((dir) =>
    http.post(`/videos/{video_id}/draft/${dir}`, async ({ params, request, response }) => {
      await latency();
      const { base_rev } = await request.json();
      const res = (dir === "undo" ? undo : redo)(params.video_id, base_rev);
      if (res.kind === "ok") return response(200).json(res.view);
      if (res.kind === "stale")
        return response(409).json({
          code: res.code,
          message: res.message,
          rev: res.rev,
          conflicts: res.conflicts,
          draft: res.draft,
        });
      return response.untyped(notFound("draft"));
    }),
  ),
  http.post("/videos/{video_id}/draft/checkout", async ({ params, request, response }) => {
    await latency();
    const body = await request.json();
    const res = checkout(params.video_id, body.version_id, body.discard ?? false);
    if (res.kind === "ok") return response(200).json(res.view);
    if (res.kind === "unsaved") {
      return response(409).json({
        code: "unsaved_changes",
        message: "The draft has unsaved changes. Save them or discard them first.",
      });
    }
    return response.untyped(notFound(res.kind === "no_version" ? "version" : "draft"));
  }),
  http.get("/videos/{video_id}/versions", async ({ params, response }) => {
    await latency();
    if (!db.videos.has(params.video_id)) return response.untyped(notFound("video"));
    return response(200).json(versionList(params.video_id));
  }),
  http.post("/videos/{video_id}/versions", async ({ params, request, response }) => {
    await latency();
    const body = await request.json();
    const res = saveVersion(params.video_id, body.base_rev, body.name, "user");
    if (res.kind === "ok") return response(201).json({ id: res.id, n: res.n });
    if (res.kind === "stale")
      return response(409).json({
        code: res.code,
        message: res.message,
        rev: res.rev,
        conflicts: res.conflicts,
        draft: res.draft,
      });
    return response.untyped(notFound("draft"));
  }),
  http.get("/versions/{version_id}", async ({ params, response }) => {
    await latency();
    const v = db.versions.get(params.version_id);
    return v ? response(200).json(versionView(v)) : response.untyped(notFound("version"));
  }),
];
