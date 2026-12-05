import type { EditDocView, PlaybackPlan, PlaybackUnit } from "@/api/types";
import { sourceAt } from "../state/plan-math";
import type { Mixer } from "./mixer";
import { activeLines } from "./frame";

/** The parts of HTMLMediaElement the engine uses (so tests can pass plain objects). */
export type MediaLike = {
  currentTime: number;
  playbackRate: number;
  muted: boolean;
  volume?: number;
  readonly paused: boolean;
  readonly seeking: boolean;
  readonly readyState: number;
  play(): Promise<void> | void;
  pause(): void;
  style?: { opacity: string };
};

type VoiceMode = EditDocView["voice"]["mode"];

export type EngineOptions = {
  /** Output time while playing (every animation frame). */
  onTick: (t: number) => void;
  /** Playback reached the end of the plan. */
  onEnd: () => void;
  makeAudio?: (url: string) => MediaLike;
  mixer?: Mixer;
  now?: () => number;
  requestFrame?: (cb: (now: number) => void) => number;
  cancelFrame?: (id: number) => void;
};

/** How far a video may drift from the output clock before it is re-seeked (seconds). */
const DRIFT_PLAYING = 0.3;
const DRIFT_PAUSED = 0.04;
/** The clip's last frame: just before its end, so the decoder lands on a frame of this clip. */
const LAST_FRAME = 0.04;

function quietPlay(m: MediaLike) {
  try {
    const p = m.play();
    if (p && typeof p.catch === "function") p.catch(() => {});
  } catch {
    // play() can throw or reject (autoplay policy, element torn down); the next frame retries.
  }
}

/**
 * Plays a PlaybackPlan (design §15) on two alternating <video> elements over the mezzanine: unit i
 * plays on element i % 2 while the other one waits, already seeked to unit i + 1, so cuts swap
 * elements instead of waiting for a seek. Output time is a wall clock that pauses while the active
 * video stalls. Freeze and hold show the unit's last frame, paused. Line audio plays from a pool.
 */
export class PlaybackEngine {
  private videos: [MediaLike, MediaLike] | null = null;
  private plan: PlaybackPlan | null = null;
  private voiceMode: VoiceMode = "none";
  private audio = new Map<string, MediaLike>();
  private sounding = new Set<string>();
  private pendingSeek = new Map<MediaLike, number>();
  private frameId: number | null = null;
  private anchorT = 0;
  private anchorWall = 0;
  private t = 0;
  playing = false;

  constructor(private opts: EngineOptions) {}

  private now() {
    return this.opts.now ? this.opts.now() : performance.now();
  }

  setVideos(a: MediaLike | null, b: MediaLike | null) {
    this.videos = a && b ? [a, b] : null;
    for (const el of this.videos ?? [])
      if (el.volume !== undefined)
        this.opts.mixer?.route(el as Required<Pick<MediaLike, "volume">>, "source");
    this.pendingSeek.clear();
    this.sync();
  }

  setPlan(plan: PlaybackPlan, voiceMode: VoiceMode) {
    this.plan = plan;
    this.voiceMode = voiceMode;
    this.opts.mixer?.setGains({
      source: plan.audio?.source_gain ?? 1,
      narration: plan.audio?.narration_gain ?? 1,
    });
    const urls = new Set(plan.lines.flatMap((l) => (l.audio_url ? [l.audio_url] : [])));
    for (const [url, el] of this.audio) {
      if (!urls.has(url)) {
        el.pause();
        if (el.volume !== undefined)
          this.opts.mixer?.release(el as Required<Pick<MediaLike, "volume">>);
        this.audio.delete(url);
      }
    }
    if (voiceMode === "ai" && this.opts.makeAudio) {
      for (const line of plan.lines) {
        const url = line.audio_url;
        if (!url) continue;
        const el = this.audio.get(url) ?? this.opts.makeAudio(url);
        const gain = "gain" in line && typeof line.gain === "number" ? line.gain : 1;
        this.audio.set(url, el);
        if (el.volume !== undefined) {
          el.volume = Math.min(1, gain);
          this.opts.mixer?.route(el as Required<Pick<MediaLike, "volume">>, "narration", gain);
        }
      }
    }
    this.stopAudio();
    this.sync();
  }

  get time() {
    return this.t;
  }

  play(t: number) {
    if (!this.plan) return;
    this.t = t >= this.plan.duration ? 0 : Math.max(0, t);
    this.anchor();
    this.opts.mixer?.wake();
    this.playing = true;
    this.opts.onTick(this.t);
    this.sync();
    this.schedule();
  }

  pause() {
    this.playing = false;
    if (this.frameId !== null) (this.opts.cancelFrame ?? cancelAnimationFrame)(this.frameId);
    this.frameId = null;
    this.stopAudio();
    this.sync();
  }

  /** Jump to output time `t` (from a seek elsewhere in the editor). Keeps playing if it was. */
  seek(t: number) {
    this.t = Math.max(0, t);
    this.anchor();
    this.stopAudio();
    this.sync();
  }

  destroy() {
    this.pause();
    for (const el of this.audio.values()) el.pause();
    this.audio.clear();
    this.opts.mixer?.destroy();
  }

  private anchor() {
    this.anchorT = this.t;
    this.anchorWall = this.now();
  }

  private schedule() {
    const raf = this.opts.requestFrame ?? requestAnimationFrame;
    this.frameId = raf(() => this.frame());
  }

  /** One animation frame while playing: advance the clock, report it, keep the media in step. */
  frame() {
    if (!this.playing || !this.plan) return;
    if (this.stalled()) {
      this.anchor(); // hold output time until the active video can play
    } else {
      this.t = this.anchorT + (this.now() - this.anchorWall) / 1000;
    }
    if (this.t >= this.plan.duration) {
      this.t = this.plan.duration;
      this.opts.onTick(this.t);
      this.pause();
      this.opts.onEnd();
      return;
    }
    this.opts.onTick(this.t);
    this.sync();
    this.schedule();
  }

  private stalled(): boolean {
    if (!this.plan || !this.videos) return false;
    const p = sourceAt(this.plan, this.t);
    if (p.kind !== "unit" || !p.moving) return false;
    const v = this.videos[p.index % 2];
    // readyState 0 means no media at all (error or no source): let the clock run instead of hanging.
    return v.seeking || (v.readyState > 0 && v.readyState < 3);
  }

  private seekTo(el: MediaLike, target: number, tolerance: number) {
    if (Math.abs(el.currentTime - target) <= tolerance) return;
    if (el.seeking && this.pendingSeek.get(el) === target) return;
    el.currentTime = target;
    this.pendingSeek.set(el, target);
  }

  /** Bring both videos and the line audio in line with output time `this.t`. */
  sync() {
    const plan = this.plan;
    if (!plan) return;
    if (this.videos) this.syncVideos(plan);
    this.syncAudio(plan);
  }

  private syncVideos(plan: PlaybackPlan) {
    const videos = this.videos!;
    const units = plan.units;
    const p = sourceAt(plan, this.t);
    let index: number;
    let target: number;
    let moving = false;
    let unit: PlaybackUnit | undefined;
    if (p.kind === "unit") {
      index = p.index;
      unit = p.unit;
      moving = p.moving;
      target = p.moving ? p.src : lastFrame(p.unit);
    } else {
      // Title card or past the end: show the next unit's first frame, or the last unit's last frame.
      const next = units.findIndex((u) => u.out_start >= this.t);
      index = next === -1 ? units.length - 1 : next;
      unit = units[index];
      target = unit ? (next === -1 ? lastFrame(unit) : unit.src[0]) : 0;
    }
    if (!unit) {
      videos.forEach((v) => v.pause());
      return;
    }
    const active = videos[index % 2];
    const standby = videos[(index + 1) % 2];
    if (active.style) active.style.opacity = "1";
    if (standby.style) standby.style.opacity = "0";
    standby.muted = true;
    active.muted = this.voiceMode !== "original";
    if (active.playbackRate !== unit.speed) active.playbackRate = unit.speed;

    if (moving && this.playing) {
      this.seekTo(active, target, active.paused ? DRIFT_PAUSED : DRIFT_PLAYING);
      if (active.paused) quietPlay(active);
    } else {
      if (!active.paused) active.pause();
      this.seekTo(active, target, DRIFT_PAUSED);
    }

    if (!standby.paused) standby.pause();
    const after = units[index + 1];
    if (after) this.seekTo(standby, after.src[0], DRIFT_PAUSED);
  }

  private syncAudio(plan: PlaybackPlan) {
    if (!this.playing || this.voiceMode !== "ai") {
      this.stopAudio();
      return;
    }
    const want = activeLines(plan, this.t);
    const keep = new Set<string>();
    for (const { line, offset } of want) {
      const el = line.audio_url ? this.audio.get(line.audio_url) : undefined;
      if (!el) continue;
      keep.add(line.line_id);
      if (!this.sounding.has(line.line_id)) {
        el.currentTime = offset;
        quietPlay(el);
        this.sounding.add(line.line_id);
      }
    }
    for (const id of [...this.sounding]) {
      if (keep.has(id)) continue;
      const url = plan.lines.find((l) => l.line_id === id)?.audio_url;
      const el = url ? this.audio.get(url) : undefined;
      el?.pause();
      this.sounding.delete(id);
    }
  }

  private stopAudio() {
    for (const el of this.audio.values()) if (!el.paused) el.pause();
    this.sounding.clear();
  }
}

function lastFrame(u: PlaybackUnit): number {
  return Math.max(u.src[0], u.src[1] - LAST_FRAME);
}
