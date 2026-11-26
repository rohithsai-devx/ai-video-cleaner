"use client";

import { FastForward, Pause, Play, Rewind } from "@phosphor-icons/react";
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";
import { formatClock, formatRate } from "@/lib/clock";
import { outputLength, toOutputTime, toSourceTime, type PlayerSegment } from "@/lib/cut-map";
import { Button } from "./button";
import { cx } from "./cx";
import {
  audioCue,
  buildWalk,
  locate,
  sourceToOutput,
  type WalkCue,
  type WalkInputUnit,
  type WalkVoice,
} from "./preview-walk";

export type PlayerProps = {
  src: string;
  duration: number;
  mode: "cleaned-preview" | "file";
  segments?: PlayerSegment[];
  chapters?: { title: string; start: number }[];
  badge?: string;
  onTime?: (t: number) => void;
  /** A controlled seek in source time. Pass a new object per request, so the same time can seek twice. */
  seekTo?: { time: number };
  /** When set, the video is muted and this voice plays from one audio element. */
  voice?: PlayerVoice;
  /**
   * The render plan (`preview.units`). When set, the cleaned preview walks it in output time
   * instead of skipping removed spans; Full recording ignores it.
   */
  plan?: WalkInputUnit[];
  /** Overrides the words after the clock, for a file that is not the original recording. */
  timeHint?: string;
};

export type PlayerVoice = WalkVoice;

/** Point the audio element at the cue; `force` re-seeks (unit boundaries), else drift over 0.3 s. */
function syncAudio(audio: HTMLAudioElement, cue: WalkCue | null, playing: boolean, force = false) {
  if (!cue) {
    if (!audio.paused) audio.pause();
    return;
  }
  if (audio.dataset.cue !== cue.url) {
    audio.dataset.cue = cue.url;
    audio.src = cue.url;
    audio.currentTime = cue.offset;
  } else if (force || Math.abs(audio.currentTime - cue.offset) > 0.3) {
    audio.currentTime = cue.offset;
  }
  audio.playbackRate = cue.rate;
  if (playing && audio.paused) void audio.play().catch(() => undefined);
  if (!playing && !audio.paused) audio.pause();
}

/** The user's own audio follows the picture in source time (Full recording, or no plan yet). */
function sourceCue(voice: PlayerVoice, time: number, rate: number): WalkCue | null {
  return voice.kind === "original" && voice.url ? { url: voice.url, offset: time, rate } : null;
}

function clamp(value: number, maximum: number): number {
  return Math.min(maximum, Math.max(0, Number.isFinite(value) ? value : 0));
}

function percent(time: number, duration: number): number {
  return duration > 0 ? (clamp(time, duration) / duration) * 100 : 0;
}

function removedAt(time: number, segments: PlayerSegment[]): PlayerSegment | undefined {
  return segments.find(
    (segment) => segment.kind === "removed" && time >= segment.start && time < segment.end,
  );
}

function speedAt(time: number, segments: PlayerSegment[]): PlayerSegment | undefined {
  return segments.find(
    (segment) => segment.kind === "speed" && time >= segment.start && time < segment.end,
  );
}

export function MediaPlayer({
  src,
  duration: givenDuration,
  mode,
  segments = [],
  chapters = [],
  badge,
  onTime,
  seekTo,
  voice,
  plan,
  timeHint,
}: PlayerProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const lastSeek = useRef<{ src: string; duration: number; request?: { time: number } }>({
    src,
    duration: givenDuration,
  });
  const [sourceTime, setSourceTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [fileDuration, setFileDuration] = useState<{ src: string; seconds: number }>();
  const isCleanedPreview = mode === "cleaned-preview";
  const walk = useMemo(
    () => (isCleanedPreview && plan && plan.length > 0 ? buildWalk(plan) : null),
    [isCleanedPreview, plan],
  );
  const [outTime, setOutTime] = useState(0);
  const outRef = useRef(0);
  const appliedRef = useRef<{ unit: number; piece: number } | null>(null);
  const cueRef = useRef<string | null>(null);
  const live = useRef({ walk, voice, playing, onTime });
  useEffect(() => {
    live.current = { walk, voice, playing, onTime };
  });

  /** Put picture and voice where the output clock says; `hard` re-seeks both. */
  function stepWalk(hard: boolean) {
    const { walk: current, voice: currentVoice, playing: isPlaying } = live.current;
    const video = videoRef.current;
    const position = current ? locate(current, outRef.current) : null;
    if (!current || !position || !video) return;
    const before = appliedRef.current;
    const unitChanged = hard || !before || before.unit !== position.unit;
    const pieceChanged = unitChanged || before?.piece !== position.piece;
    appliedRef.current = { unit: position.unit, piece: position.piece };
    if (position.holding) {
      if (!video.paused) video.pause();
      if (Math.abs(video.currentTime - position.sourceTime) > 0.05) {
        video.currentTime = position.sourceTime;
      }
    } else {
      video.playbackRate = position.speed;
      if (pieceChanged || Math.abs(video.currentTime - position.sourceTime) > 0.3) {
        video.currentTime = position.sourceTime;
      }
      if (isPlaying && video.paused) void video.play().catch(() => undefined);
      if (!isPlaying && !video.paused) video.pause();
    }
    const audio = audioRef.current;
    if (audio && currentVoice) {
      const cue = audioCue(current, position, currentVoice);
      // A cue that starts part-way through a unit (a line's lead-in ending) re-seeks like a new unit.
      const cueKey = cue ? `${position.unit}|${cue.url}` : null;
      const cueStarted = cueKey !== null && cueKey !== cueRef.current;
      cueRef.current = cueKey;
      syncAudio(audio, cue, isPlaying, unitChanged || cueStarted);
    }
    setSourceTime(position.sourceTime);
    setOutTime(outRef.current);
    live.current.onTime?.(position.sourceTime);
  }
  // A played file knows its own length; the given duration covers the time before metadata loads.
  const duration =
    mode === "file" && fileDuration?.src === src ? fileDuration.seconds : givenDuration;
  const displayDuration = walk
    ? walk.total
    : isCleanedPreview
      ? outputLength(duration, segments)
      : duration;
  const displayTime = walk
    ? outTime
    : isCleanedPreview
      ? toOutputTime(sourceTime, segments)
      : sourceTime;
  const walkSpeed = walk ? locate(walk, outTime)?.speed : undefined;
  const activeSpeed = walk
    ? walkSpeed && walkSpeed !== 1
      ? { speed: walkSpeed }
      : undefined
    : isCleanedPreview
      ? speedAt(sourceTime, segments)
      : undefined;
  const activeRemoved = mode === "file" ? removedAt(sourceTime, segments) : undefined;

  function seekSource(time: number) {
    if (walk) {
      seekDisplay(sourceToOutput(walk, time));
      return;
    }
    const video = videoRef.current;
    const next = clamp(time, duration);
    if (video) video.currentTime = next;
    if (video && !isCleanedPreview) video.playbackRate = 1;
    setSourceTime(next);
    onTime?.(next);
  }

  function seekDisplay(time: number) {
    const bounded = clamp(time, displayDuration);
    if (walk) {
      outRef.current = bounded;
      stepWalk(true);
      return;
    }
    seekSource(isCleanedPreview ? toSourceTime(bounded, segments) : bounded);
  }

  function seekBy(delta: number) {
    seekDisplay(displayTime + delta);
  }

  function togglePlayback() {
    const video = videoRef.current;
    if (!video) return;
    if (walk) {
      if (!playing && outRef.current >= walk.total) outRef.current = 0;
      setPlaying(!playing);
      return;
    }
    if (playing) {
      video.pause();
      setPlaying(false);
    } else {
      setPlaying(true);
      void video.play().catch(() => setPlaying(false));
    }
  }

  function handleVideoKeyDown(event: KeyboardEvent<HTMLVideoElement>) {
    if (event.key === " " || event.key.toLowerCase() === "k") {
      event.preventDefault();
      togglePlayback();
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      seekBy(-5);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      seekBy(5);
    }
  }

  function handleSeekChange(event: ChangeEvent<HTMLInputElement>) {
    seekDisplay(Number(event.currentTarget.value));
  }

  /** A seek requested by the parent, in source time. */
  function applySeek(time: number) {
    if (walk) {
      outRef.current = sourceToOutput(walk, time);
      stepWalk(true);
      return;
    }
    if (videoRef.current) videoRef.current.currentTime = time;
    setSourceTime(time);
    onTime?.(time);
  }

  useEffect(() => {
    if (seekTo === undefined) {
      lastSeek.current = { src, duration };
      return;
    }
    if (
      lastSeek.current.src === src &&
      lastSeek.current.duration === duration &&
      lastSeek.current.request === seekTo
    ) {
      return;
    }
    lastSeek.current = { src, duration, request: seekTo };
    applySeek(clamp(seekTo.time, duration));
    // applySeek reads the current walk; walk is a dependency so a new plan re-maps the seek
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seekTo, src, duration, onTime, walk]);

  // A new plan (mode switch or draft edit) keeps the picture where it is; voice flips keep output time.
  useEffect(() => {
    if (!walk) return;
    outRef.current = sourceToOutput(walk, videoRef.current?.currentTime ?? 0);
    appliedRef.current = null;
    stepWalk(true);
  }, [walk]);

  useEffect(() => {
    if (walk) stepWalk(true);
  }, [voice, playing, walk]);

  // The output clock: wall time drives the walk; picture and voice are corrected to it.
  useEffect(() => {
    if (!walk || !playing) return;
    let last = performance.now();
    const id = window.setInterval(() => {
      const now = performance.now();
      outRef.current = Math.min(walk.total, outRef.current + (now - last) / 1000);
      last = now;
      if (outRef.current >= walk.total) setPlaying(false);
      stepWalk(false);
    }, 40);
    return () => window.clearInterval(id);
  }, [walk, playing]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || walk) return;
    if (!isCleanedPreview) video.playbackRate = 1;
    const update = () => {
      let time = video.currentTime;
      if (isCleanedPreview) {
        const removed = removedAt(time, segments);
        if (removed) {
          time = removed.end;
          video.currentTime = time;
        }
        const speed = speedAt(time, segments)?.speed;
        video.playbackRate = speed && Number.isFinite(speed) && speed > 0 ? speed : 1;
      } else {
        video.playbackRate = 1;
      }
      setSourceTime(time);
      onTime?.(time);
      const audio = audioRef.current;
      if (audio && voice) {
        syncAudio(audio, sourceCue(voice, time, video.playbackRate), !video.paused);
      }
    };
    video.addEventListener("timeupdate", update);
    video.addEventListener("seeked", update);
    video.addEventListener("play", update);
    video.addEventListener("pause", update);

    let frameId: number | undefined;
    if ("requestVideoFrameCallback" in video) {
      const onFrame = () => {
        update();
        frameId = video.requestVideoFrameCallback(onFrame);
      };
      frameId = video.requestVideoFrameCallback(onFrame);
    }
    return () => {
      video.removeEventListener("timeupdate", update);
      video.removeEventListener("seeked", update);
      video.removeEventListener("play", update);
      video.removeEventListener("pause", update);
      if (frameId !== undefined) video.cancelVideoFrameCallback(frameId);
    };
    // a new voice (the switch flipped) re-cues at the same position
  }, [mode, segments, onTime, duration, isCleanedPreview, voice, walk]);

  // Cue the voice when it changes (switch flipped) or play/pause is pressed, without waiting for a frame.
  useEffect(() => {
    const audio = audioRef.current;
    const video = videoRef.current;
    if (!audio || !video || !voice || walk) return;
    syncAudio(audio, sourceCue(voice, video.currentTime, video.playbackRate), playing);
  }, [voice, playing, walk]);

  const hint =
    timeHint ??
    (walk
      ? "of the cleaned video"
      : isCleanedPreview
        ? "of the cleaned video · skips removed parts"
        : "of your original recording");

  return (
    <section aria-label="Video preview" className="flex flex-col gap-3">
      <div className="relative aspect-video overflow-hidden rounded-xl bg-player">
        <video
          ref={videoRef}
          aria-label={badge ?? "Video player"}
          src={src}
          muted={voice !== undefined}
          tabIndex={0}
          preload="metadata"
          className="size-full object-contain focus-visible:outline-2 focus-visible:outline-offset-[-4px] focus-visible:outline-white"
          onKeyDown={handleVideoKeyDown}
          // The walk pauses the video for held frames, so only the output clock owns `playing` there.
          onPlay={walk ? undefined : () => setPlaying(true)}
          onPause={walk ? undefined : () => setPlaying(false)}
          onEnded={walk ? undefined : () => setPlaying(false)}
          onLoadedMetadata={(event) => {
            const seconds = event.currentTarget.duration;
            if (Number.isFinite(seconds) && seconds > 0) setFileDuration({ src, seconds });
          }}
        />
        {voice ? <audio ref={audioRef} data-testid="voice-audio" preload="auto" /> : null}
        {badge ? (
          <span className="pointer-events-none absolute left-3 top-3 rounded-lg bg-ink/75 px-2.5 py-1 text-xs font-medium text-white">
            {badge}
          </span>
        ) : null}
        {activeSpeed?.speed ? (
          <span className="pointer-events-none absolute right-3 top-3 rounded-lg bg-accent-soft px-2.5 py-1 text-xs font-medium text-ink">
            {formatRate(activeSpeed.speed)}×
          </span>
        ) : null}
        {activeRemoved ? (
          <span className="absolute inset-x-3 bottom-3 rounded-lg bg-ink/80 px-3 py-2 text-center text-xs font-medium text-white">
            Removed in the cleaned version · {activeRemoved.label.toLowerCase()}
          </span>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant="secondary"
          aria-label="Back 5 seconds"
          onClick={() => seekBy(-5)}
          size="icon"
        >
          <Rewind size={18} aria-hidden="true" />
        </Button>
        <Button
          aria-label={playing ? "Pause" : "Play"}
          aria-pressed={playing}
          onClick={togglePlayback}
          size="icon"
        >
          {playing ? <Pause size={18} aria-hidden="true" /> : <Play size={18} aria-hidden="true" />}
        </Button>
        <Button
          variant="secondary"
          aria-label="Forward 5 seconds"
          onClick={() => seekBy(5)}
          size="icon"
        >
          <FastForward size={18} aria-hidden="true" />
        </Button>
        <p className="m-0 min-w-0 flex-1 font-mono text-sm tabular-nums text-muted">
          {formatClock(displayTime)} {hint}
        </p>
      </div>

      <div role="group" aria-label="Video position" className="relative flex h-11 items-center">
        <div aria-hidden="true" className="absolute inset-x-0 h-1 rounded-full bg-line" />
        <div
          aria-hidden="true"
          className="absolute left-0 h-1 rounded-full bg-ink"
          style={{ width: `${percent(displayTime, displayDuration)}%` }}
        />
        {mode === "file"
          ? segments
              .filter((segment) => segment.kind === "removed")
              .map((segment) => (
                <div
                  key={`${segment.start}-${segment.end}-${segment.label}`}
                  aria-label={`Removed in the cleaned version · ${segment.label.toLowerCase()}`}
                  title={`${segment.label} · ${formatClock(segment.start)} to ${formatClock(segment.end)}`}
                  className="pointer-events-none absolute inset-y-0 z-10 border-x border-line-strong"
                  style={{
                    left: `${percent(segment.start, duration)}%`,
                    width: `${Math.max(0.5, percent(segment.end - segment.start, duration))}%`,
                    backgroundImage:
                      "repeating-linear-gradient(45deg, var(--color-line-strong) 0 4px, transparent 4px 8px)",
                  }}
                />
              ))
          : null}
        <input
          type="range"
          role="slider"
          aria-label="Seek"
          aria-valuetext={`${formatClock(displayTime)} of ${formatClock(displayDuration)}`}
          min={0}
          max={displayDuration}
          step={0.1}
          value={clamp(displayTime, displayDuration)}
          onChange={handleSeekChange}
          className={cx(
            "absolute inset-x-0 z-20 h-full w-full cursor-pointer appearance-none bg-transparent",
            "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink",
            "[&::-webkit-slider-runnable-track]:h-1 [&::-webkit-slider-runnable-track]:bg-transparent",
            "[&::-moz-range-track]:h-1 [&::-moz-range-track]:bg-transparent",
            "[&::-webkit-slider-thumb]:size-4 [&::-webkit-slider-thumb]:appearance-none",
            "[&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:bg-ink",
            "[&::-webkit-slider-thumb]:shadow-[0_0_0_2px_white]",
            "[&::-moz-range-thumb]:size-4 [&::-moz-range-thumb]:rounded-full",
            "[&::-moz-range-thumb]:border-0 [&::-moz-range-thumb]:bg-ink",
          )}
        />
        {chapters.map((chapter) => {
          const chapterTime = walk
            ? sourceToOutput(walk, chapter.start)
            : isCleanedPreview
              ? toOutputTime(chapter.start, segments)
              : chapter.start;
          return (
            <button
              key={`${chapter.title}-${chapter.start}`}
              type="button"
              aria-label={`Jump to ${chapter.title} at ${formatClock(chapter.start)}`}
              title={chapter.title}
              onClick={() => seekSource(chapter.start)}
              className="absolute top-0 z-30 flex size-11 -translate-x-1/2 items-center justify-center rounded-full focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ink"
              style={{ left: `${percent(chapterTime, displayDuration)}%` }}
            >
              <span aria-hidden="true" className="size-2 rounded-full bg-ink-2 ring-2 ring-white" />
            </button>
          );
        })}
      </div>
    </section>
  );
}
