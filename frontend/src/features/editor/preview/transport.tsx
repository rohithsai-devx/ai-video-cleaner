"use client";

import { CornersIn, CornersOut, Pause, Play } from "@phosphor-icons/react";
import { IconButton } from "../chrome";
import { usePlayhead } from "../state/editor-store";
import { formatTime } from "../state/plan-math";
import { useEditorDoc } from "../state/use-draft";
import { useIsFullscreen, useStageElement } from "./stage-store";

/** The bar under the preview: play/pause, time, original → cleaned length, fullscreen. */
export function Transport() {
  const { data } = useEditorDoc();
  const { t, playing, playhead } = usePlayhead();
  const stage = useStageElement();
  const fullscreen = useIsFullscreen();
  const duration = data?.plan.duration ?? 0;
  const original = data?.media?.source.duration ?? null;
  const canPlay = Boolean(data && duration > 0);
  const canFullscreen =
    stage !== null && typeof document !== "undefined" && document.fullscreenEnabled !== false;

  function toggleFullscreen() {
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
    else void stage?.requestFullscreen?.().catch(() => {});
  }

  return (
    <div className="flex h-11 shrink-0 items-center gap-2.5 border-t border-ed-line bg-ed-chrome px-3.5">
      <button
        type="button"
        aria-label={playing ? "Pause" : "Play"}
        title={playing ? "Pause (Space)" : "Play (Space)"}
        disabled={!canPlay}
        onClick={() => playhead.toggle()}
        className="inline-flex size-8 items-center justify-center rounded-full bg-ed-text text-ed-page transition-colors hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent disabled:opacity-40"
      >
        {playing ? (
          <Pause size={15} weight="fill" aria-hidden="true" />
        ) : (
          <Play size={15} weight="fill" aria-hidden="true" />
        )}
      </button>
      <span className="font-mono text-xs text-ed-muted" aria-label="Playback time">
        <span className="text-ed-text">{formatTime(Math.min(t, duration))}</span> /{" "}
        {formatTime(duration)}
      </span>
      <span className="flex-1" />
      {data && original !== null ? (
        <span className="text-xs text-ed-muted">
          Original {formatTime(original)} →{" "}
          <span className="font-medium text-ed-text">{formatTime(duration)}</span>
        </span>
      ) : null}
      <IconButton
        label={fullscreen ? "Exit full screen" : "Full screen"}
        disabled={!canFullscreen}
        onClick={toggleFullscreen}
      >
        {fullscreen ? (
          <CornersIn size={16} aria-hidden="true" />
        ) : (
          <CornersOut size={16} aria-hidden="true" />
        )}
      </IconButton>
    </div>
  );
}
