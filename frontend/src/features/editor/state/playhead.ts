import { useSyncExternalStore } from "react";

/**
 * Output-time playhead, kept outside React state so the preview can update it every frame and
 * only the components that read it re-render.
 */
export type PlayheadSnapshot = { t: number; playing: boolean };

export class Playhead {
  private snap: PlayheadSnapshot = { t: 0, playing: false };
  private listeners = new Set<() => void>();
  /** Bumped on every explicit seek, so the preview can tell a seek from its own ticks. */
  seekCount = 0;

  get = (): PlayheadSnapshot => this.snap;

  subscribe = (fn: () => void): (() => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };

  private set(next: PlayheadSnapshot) {
    if (next.t === this.snap.t && next.playing === this.snap.playing) return;
    this.snap = next;
    this.listeners.forEach((l) => l());
  }

  /** The user (or a panel) moves the playhead. */
  seek(t: number) {
    this.seekCount += 1;
    this.set({ ...this.snap, t: Math.max(0, t) });
  }

  /** The preview reports where playback is. */
  tick(t: number) {
    this.set({ ...this.snap, t: Math.max(0, t) });
  }

  setPlaying(playing: boolean) {
    this.set({ ...this.snap, playing });
  }

  toggle() {
    this.setPlaying(!this.snap.playing);
  }
}

export function usePlayheadState(playhead: Playhead): PlayheadSnapshot {
  return useSyncExternalStore(playhead.subscribe, playhead.get, playhead.get);
}
