"use client";

import { CaretLeft } from "@phosphor-icons/react";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { $api } from "@/api/client";
import type { components } from "@/api/generated/schema";
import { Badge } from "@/ui/badge";
import { Skeleton } from "@/ui/skeleton";
import { formatDuration } from "./video-status";

type Video = components["schemas"]["Video"];

export type ShareSlot = (video: Video) => ReactNode;

/** The recording as uploaded: player, facts, and the raw share. The editor replaces this in step 2. */
export function VideoScreen({ id, renderShare }: { id: string; renderShare?: ShareSlot }) {
  const [failedPlaybackUrl, setFailedPlaybackUrl] = useState<string | null>(null);
  const video = $api.useQuery("get", "/videos/{video_id}", { params: { path: { video_id: id } } });
  const v = video.data;
  const sourceUrl = v?.playback_url ?? null;

  return (
    <div className="min-h-screen bg-canvas text-ink">
      <header className="flex min-h-16 items-center gap-4 border-b border-line bg-surface px-4 sm:px-8">
        <Link
          href="/library"
          className="inline-flex items-center gap-2 text-sm text-muted no-underline hover:text-ink"
        >
          <CaretLeft size={16} aria-hidden="true" />
          Library
        </Link>
        <span className="text-line-strong">/</span>
        <span className="truncate text-sm font-medium">{v?.title ?? ""}</span>
      </header>

      <main className="mx-auto flex max-w-[960px] flex-col gap-4 px-6 py-8">
        {video.isPending ? (
          <>
            <Skeleton className="aspect-video rounded-3xl" />
            <Skeleton className="h-6 w-1/2" />
          </>
        ) : video.isError || !v ? (
          <p role="alert" className="text-sm text-danger">
            Could not load this video.
          </p>
        ) : (
          <>
            <div className="aspect-video overflow-hidden rounded-[20px] bg-player">
              {sourceUrl && failedPlaybackUrl !== sourceUrl ? (
                <video
                  src={sourceUrl}
                  poster={v.poster_url ?? undefined}
                  controls
                  preload="metadata"
                  className="size-full"
                  onError={() => setFailedPlaybackUrl(sourceUrl)}
                />
              ) : (
                <div className="relative flex size-full items-center justify-center text-sm text-white/70">
                  {sourceUrl ? "Could not load this video." : "Video is not available yet"}
                </div>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="m-0 text-[26px] font-semibold text-ink">{v.title}</h1>
              <Badge tone="neutral">Original recording</Badge>
              {v.duration_s != null || (v.width != null && v.height != null) ? (
                <span className="font-mono text-sm text-muted">
                  {[
                    formatDuration(v.duration_s),
                    v.width != null && v.height != null ? `${v.width} × ${v.height}` : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              ) : null}
            </div>
            {sourceUrl ? renderShare?.(v) : null}
          </>
        )}
      </main>
    </div>
  );
}
