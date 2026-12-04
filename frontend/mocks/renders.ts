import type { Job, PlaybackPlan, RenderPreset } from "@/api/types";
import { emitVideo } from "./bus";
import { later, uuid } from "./clock";
import { db, type RenderRow } from "./db";
import { POSTER_URL, SAMPLE_MP4_URL } from "./media";
import { planFor } from "./views";

/**
 * Simulated render jobs, cached per (version, preset): progress updates over about 6 s. mp4 presets point at the sample recording, gif at the poster, srt at a
 * data: URL holding real SRT text built from the version's plan captions.
 */
const RENDER_MS = 6000;
const TICKS = 6;

const stamp = (s: number) => {
  const ms = Math.round(s * 1000);
  const p = (n: number, w = 2) => String(n).padStart(w, "0");
  return `${p(Math.floor(ms / 3_600_000))}:${p(Math.floor(ms / 60_000) % 60)}:${p(Math.floor(ms / 1000) % 60)},${p(ms % 1000, 3)}`;
};

export function toSrt(plan: PlaybackPlan): string {
  return plan.captions
    .map((c, i) => `${i + 1}\n${stamp(c.out_start)} --> ${stamp(c.out_end)}\n${c.text}\n`)
    .join("\n");
}

function outputUrl(row: RenderRow): string {
  if (row.preset === "gif") return POSTER_URL;
  if (row.preset === "srt") {
    const version = db.versions.get(row.version_id)!;
    return `data:application/x-subrip;charset=utf-8,${encodeURIComponent(toSrt(planFor(row.video_id, version.doc)))}`;
  }
  return SAMPLE_MP4_URL;
}

export function createRender(
  videoId: string,
  versionId: string,
  preset: RenderPreset,
): { kind: "ok"; render_id: string; job: Job } | { kind: "missing" } {
  const version = db.versions.get(versionId);
  if (!version || version.video_id !== videoId) return { kind: "missing" };
  const cached = [...db.renders.values()].find(
    (r) =>
      r.version_id === versionId &&
      r.preset === preset &&
      !["failed", "cancelled"].includes(r.job.status),
  );
  if (cached) return { kind: "ok", render_id: cached.id, job: cached.job };
  const id = uuid();
  const row: RenderRow = {
    id,
    video_id: videoId,
    version_id: versionId,
    preset,
    job: {
      id: uuid(),
      kind: "render",
      subject_id: id,
      status: "queued",
      pct: 0,
      error: null,
      cancellable: true,
    },
    url: null,
  };
  db.renders.set(row.id, row);
  for (let i = 1; i <= TICKS; i++) {
    later((RENDER_MS / TICKS) * i, () => {
      if (!db.renders.has(row.id) || row.job.status === "cancelled") return;
      if (i < TICKS) {
        row.job.status = "running";
        row.job.pct = Math.round((i / TICKS) * 100);
        emitVideo(videoId, { type: "job.updated", data: { ...row.job } });
        return;
      }
      row.job.status = "done";
      row.job.pct = 100;
      row.url = outputUrl(row);
      row.job.cancellable = false;
      emitVideo(videoId, { type: "job.updated", data: { ...row.job } });
    });
  }
  return { kind: "ok", render_id: row.id, job: row.job };
}
