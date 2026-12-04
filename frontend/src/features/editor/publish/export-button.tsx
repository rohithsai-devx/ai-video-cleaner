"use client";

import {
  CheckCircle,
  DownloadSimple,
  Export,
  FileText,
  FilmStrip,
  Gif,
} from "@phosphor-icons/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { $api, fetchClient } from "@/api/client";
import type { RenderPreset } from "@/api/types";
import { cx } from "@/ui/cx";
import { EdButton } from "../chrome";
import { useEditor } from "../state/editor-store";
import { errorMessage } from "../state/use-draft";
import { Modal, VersionPicker } from "./modal";
import { isFinished, PRESETS, presetLabel, progressPct } from "./publish-options";
import { usePublishVersion } from "./use-publish-version";

type Request = { version_id: string; preset: RenderPreset };

/**
 * Export (design §10): pick a version and a preset, render from the original recording, follow
 * progress, download. The render keeps going when the dialog closes; reopening shows it.
 */
export function ExportButton() {
  const { videoId } = useEditor();
  const qc = useQueryClient();
  const picker = usePublishVersion();
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState<string | null>(null);
  const [preset, setPreset] = useState<RenderPreset>("mp4_1080");
  const [renderId, setRenderId] = useState<string | null>(null);
  const [request, setRequest] = useState<Request | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const render = $api.useQuery(
    "get",
    "/renders/{render_id}",
    { params: { path: { render_id: renderId ?? "" } } },
    {
      enabled: renderId !== null,
      refetchInterval: (q) => (isFinished(q.state.data?.job) ? false : 1000),
    },
  );
  const r = renderId !== null ? render.data : undefined;
  const picked = choice ?? picker.selected;

  async function cancelExport() {
    if (!r?.job.cancellable) return;
    setStarting(true);
    setError(null);
    try {
      const res = await fetchClient.POST("/jobs/{job_id}/cancel", {
        params: { path: { job_id: r.job.id } },
      });
      if (!res.data) throw new Error(errorMessage(res.error, "Could not cancel the export."));
      await qc.invalidateQueries({ queryKey: ["get", "/renders/{render_id}"] });
    } catch (e) {
      setError(errorMessage(e, "Could not cancel the export."));
    } finally {
      setStarting(false);
    }
  }

  async function start(req: Request | null) {
    setStarting(true);
    setError(null);
    try {
      const body = req ?? { version_id: await picker.resolve(picked), preset };
      setRequest(body);
      const res = await fetchClient.POST("/videos/{video_id}/renders", {
        params: { path: { video_id: videoId } },
        body,
      });
      if (!res.data) throw new Error(errorMessage(res.error, "Could not start the export."));
      const id = res.data.render_id;
      if (id === renderId) {
        await qc.invalidateQueries({ queryKey: ["get", "/renders/{render_id}"] });
      }
      setRenderId(id);
    } catch (e) {
      setError(errorMessage(e, "Could not start the export."));
    } finally {
      setStarting(false);
    }
  }

  function reset() {
    setRenderId(null);
    setRequest(null);
    setError(null);
    setChoice(null);
  }

  const busy = starting || picker.saving;
  const versionLabel = request
    ? picker.versions?.find((v) => v.id === request.version_id)
    : undefined;

  return (
    <>
      <EdButton
        tone="accent"
        onClick={() => {
          if (renderId === null) setChoice(null);
          setOpen(true);
        }}
      >
        <Export size={14} aria-hidden="true" />
        Export
      </EdButton>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="Export"
        width={520}
        description={renderId === null ? "Choose a version and download format." : undefined}
        footer={
          renderId === null ? (
            <>
              <EdButton onClick={() => setOpen(false)}>Cancel</EdButton>
              <EdButton
                tone="accent"
                disabled={busy || picker.loading || !picked}
                onClick={() => void start(null)}
              >
                {busy ? "Starting…" : "Export"}
              </EdButton>
            </>
          ) : r?.job.status === "done" ? (
            <>
              <EdButton onClick={reset}>Export another</EdButton>
              <EdButton onClick={() => setOpen(false)}>Close</EdButton>
            </>
          ) : r?.job.status === "failed" || r?.job.status === "cancelled" ? (
            <>
              <EdButton onClick={reset}>Change settings</EdButton>
              <EdButton tone="accent" disabled={busy} onClick={() => void start(request)}>
                Retry
              </EdButton>
            </>
          ) : (
            <>
              {r?.job.cancellable ? (
                <EdButton disabled={busy} onClick={() => void cancelExport()}>
                  Cancel export
                </EdButton>
              ) : null}
              <EdButton onClick={() => setOpen(false)}>Close</EdButton>
            </>
          )
        }
      >
        {renderId === null ? (
          <>
            <VersionPicker
              value={picked}
              options={picker.options}
              onChange={setChoice}
              disabled={busy || picker.loading}
            />
            <fieldset className="mt-4 border-0 p-0">
              <legend className="mb-1.5 p-0 text-[11.5px] font-medium text-ed-muted">Format</legend>
              <div className="grid grid-cols-1 gap-2 min-[460px]:grid-cols-2">
                {PRESETS.map((p) => (
                  <label
                    key={p.value}
                    className={cx(
                      "flex cursor-pointer items-center gap-3 rounded-xl border p-3 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ed-accent",
                      preset === p.value
                        ? "border-ed-accent bg-ed-accent/10"
                        : "border-ed-line2 bg-ed-panel hover:bg-ed-hover",
                    )}
                  >
                    <input
                      type="radio"
                      name="export-preset"
                      value={p.value}
                      checked={preset === p.value}
                      disabled={busy}
                      onChange={() => setPreset(p.value)}
                      className="size-4 shrink-0 accent-action"
                    />
                    <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-ed-raised text-ed-accent2">
                      {p.value === "srt" ? (
                        <FileText size={19} aria-hidden="true" />
                      ) : p.value === "gif" ? (
                        <Gif size={19} aria-hidden="true" />
                      ) : (
                        <FilmStrip size={19} aria-hidden="true" />
                      )}
                    </span>
                    <span className="flex min-w-0 flex-col gap-0.5">
                      <span className="font-medium">{p.label}</span>
                      <span className="text-xs text-ed-muted">{p.hint}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
            {error ? (
              <p role="alert" className="m-0 mt-3 text-[12.5px] text-ed-danger">
                {error}
              </p>
            ) : null}
          </>
        ) : (
          <div className="mt-4">
            <div className="text-[12.5px] text-ed-muted">
              {request ? presetLabel(request.preset) : ""}
              {versionLabel ? ` · v${versionLabel.n} · ${versionLabel.name}` : ""}
            </div>
            {r?.job.status === "done" ? (
              <div className="mt-3 flex flex-col gap-3 rounded-xl border border-ed-line2 bg-ed-panel p-4">
                <p role="status" className="m-0 flex items-center gap-2 text-ed-ok">
                  <CheckCircle size={18} aria-hidden="true" />
                  Your export is ready.
                </p>
                {r.url ? (
                  <a
                    href={r.url}
                    download={`stepwise.${r.preset === "srt" ? "srt" : r.preset === "gif" ? "gif" : "mp4"}`}
                    className="inline-flex h-9 items-center justify-center gap-2 rounded-lg bg-action px-3 font-medium text-on-action no-underline hover:bg-action-hover"
                  >
                    <DownloadSimple size={15} aria-hidden="true" />
                    Download
                  </a>
                ) : null}
              </div>
            ) : r?.job.status === "failed" || r?.job.status === "cancelled" ? (
              <p role="alert" className="m-0 mt-3 text-[12.5px] text-ed-danger">
                {r.job.status === "cancelled"
                  ? "Export cancelled."
                  : r.job.error?.message || "The export failed."}
              </p>
            ) : (
              <div className="mt-3">
                <div
                  role="progressbar"
                  aria-label="Export progress"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={progressPct(r?.job)}
                  className="h-1.5 overflow-hidden rounded-full bg-ed-line2"
                >
                  <div
                    className="h-full rounded-full bg-ed-accent transition-[width] duration-500"
                    style={{ width: `${progressPct(r?.job)}%` }}
                  />
                </div>
                <div className="mt-1.5 text-[12px] text-ed-dim">
                  {render.isError
                    ? "Could not check the export's progress."
                    : r?.job.status === "running"
                      ? `Rendering… ${progressPct(r?.job)}%`
                      : "Waiting to start…"}
                  {" You can close this window while the export runs."}
                </div>
              </div>
            )}
            {error ? (
              <p role="alert" className="m-0 mt-3 text-[12.5px] text-ed-danger">
                {error}
              </p>
            ) : null}
          </div>
        )}
      </Modal>
    </>
  );
}
