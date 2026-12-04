import { emitVideo } from "../bus";
import { latency } from "../clock";
import { db } from "../db";
import { createRender } from "../renders";
import { http, notFound } from "./http";

/** Renders: queue (cached per version + preset) and poll. Design §10, §15. */
export const renderHandlers = [
  http.post("/videos/{video_id}/renders", async ({ params, request, response }) => {
    await latency();
    const body = await request.json();
    const res = createRender(params.video_id, body.version_id, body.preset);
    return res.kind === "ok"
      ? response(202).json({ render_id: res.render_id, job: res.job })
      : response.untyped(notFound("version"));
  }),
  http.get("/renders/{render_id}", async ({ params, response }) => {
    await latency();
    const row = db.renders.get(params.render_id);
    if (!row) return response.untyped(notFound("render"));
    return response(200).json({
      id: row.id,
      version_id: row.version_id,
      preset: row.preset,
      job: row.job,
      url: row.url,
    });
  }),
  http.get("/jobs/{job_id}", async ({ params, response }) => {
    await latency();
    const row = [...db.renders.values()].find((r) => r.job.id === params.job_id);
    return row ? response(200).json(row.job) : response.untyped(notFound("job"));
  }),
  http.post("/jobs/{job_id}/cancel", async ({ params, response }) => {
    await latency();
    const row = [...db.renders.values()].find((r) => r.job.id === params.job_id);
    if (!row) return response.untyped(notFound("job"));
    if (row.job.status === "cancelled") return response(202).json(row.job);
    if (!row.job.cancellable)
      return response(409).json({
        code: "not_cancellable",
        message: "This export can no longer be cancelled.",
        status: row.job.status,
      });
    row.job = { ...row.job, status: "cancelled", cancellable: false };
    emitVideo(row.video_id, { type: "job.updated", data: row.job });
    return response(202).json(row.job);
  }),
];
