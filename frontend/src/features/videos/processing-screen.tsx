"use client";

import { ThemeToggle } from "@/ui/theme-toggle";
import { CaretLeft, Warning } from "@phosphor-icons/react";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect } from "react";
import { streamVideo } from "@/api/sse";
import type { Video } from "@/api/types";
import { Stepper } from "@/ui/stepper";
import { failureText, processingSteps } from "./processing-steps";

/** Shown while a video is not ready for the editor. A status event refetches the video, and the
 * route swaps to the editor once it is ready. */
export function ProcessingScreen({ video }: { video: Video }) {
  const qc = useQueryClient();
  const failed = video.status === "failed";

  useEffect(() => {
    if (failed) return;
    const refresh = () => void qc.invalidateQueries({ queryKey: ["get", "/videos/{video_id}"] });
    return streamVideo(video.id, {
      onEvent: (event) => {
        if (event.type === "video.status") refresh();
      },
      // A status change between loading the video and the stream opening would otherwise be missed.
      onState: (state) => {
        if (state === "open") refresh();
      },
    });
  }, [video.id, failed, qc]);

  return (
    <div className="min-h-dvh bg-canvas text-ink">
      <header className="flex h-16 items-center gap-4 border-b border-line bg-ed-chrome px-4 sm:px-8">
        <Link
          href="/library"
          className="inline-flex items-center gap-2 text-sm text-muted hover:text-ink"
        >
          <CaretLeft size={16} aria-hidden />
          Library
        </Link>
        <span className="text-line-strong" aria-hidden>
          /
        </span>
        <span className="truncate text-sm font-medium">{video.title}</span>
        <ThemeToggle className="ml-auto" />
      </header>

      <main className="mx-auto flex max-w-[640px] flex-col gap-6 px-4 py-12 sm:px-8">
        {video.poster_url ? (
          // eslint-disable-next-line @next/next/no-img-element -- signed, short-lived GCS URL; next/image cannot cache it
          <img
            src={video.poster_url}
            alt=""
            width={1280}
            height={720}
            className="aspect-video w-full rounded-3xl border border-line bg-sunken object-cover"
          />
        ) : null}

        <section className="flex flex-col gap-5 rounded-3xl border border-line bg-surface p-6 sm:p-8">
          {failed ? (
            <div role="alert" className="flex flex-col items-start gap-3">
              <h1 className="flex items-center gap-2 font-display text-2xl">
                <Warning size={22} className="text-danger" aria-hidden />
                This video could not be prepared
              </h1>
              <p className="text-sm leading-normal text-muted">{failureText(video)}</p>
              <Link
                href="/library"
                className="inline-flex min-h-11 items-center rounded-xl bg-action px-5 text-sm font-medium text-on-action hover:bg-action-hover"
              >
                Back to library
              </Link>
            </div>
          ) : (
            <>
              <div className="flex flex-col gap-1.5">
                <h1 aria-live="polite" className="font-display text-2xl">
                  {video.status === "drafting"
                    ? "Writing your first draft"
                    : video.status === "uploading"
                      ? "Waiting for the upload"
                      : "Preparing your video"}
                </h1>
                <p className="text-sm leading-normal text-muted">
                  The editor opens here when the draft is ready. You can leave this page: the video
                  stays in your library.
                </p>
              </div>
              <Stepper steps={processingSteps(video.status)} />
              {video.intent ? (
                <p className="border-t border-line pt-4 text-[13px] text-muted">
                  <span className="font-medium text-ink">For: </span>
                  {video.intent}
                </p>
              ) : null}
            </>
          )}
        </section>
      </main>
    </div>
  );
}
