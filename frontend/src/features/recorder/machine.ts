/** Pure recorder state machine: idle -> choosing -> recording <-> paused -> stopping -> recorded | error. */

export const MAX_RECORDING_MS = 15 * 60 * 1000;

export type RecorderStatus =
  "idle" | "choosing" | "recording" | "paused" | "stopping" | "recorded" | "error";
export type StopReason = "user" | "limit" | "share-ended";

export type RecorderState = {
  status: RecorderStatus;
  elapsedMs: number;
  /** The display stream arrived without an audio track (tab/system audio not shared). */
  noTabAudio: boolean;
  stopReason: StopReason | null;
  error: string | null;
};

export type RecorderEvent =
  | { type: "START" }
  | { type: "CANCEL" }
  | { type: "STREAM_READY"; hasDisplayAudio: boolean }
  | { type: "TICK"; deltaMs: number }
  | { type: "PAUSE" }
  | { type: "RESUME" }
  | { type: "STOP" }
  | { type: "SHARE_ENDED" }
  | { type: "RECORDER_STOPPED" }
  | { type: "FAIL"; message: string }
  | { type: "RESET" };

export const initialRecorderState: RecorderState = {
  status: "idle",
  elapsedMs: 0,
  noTabAudio: false,
  stopReason: null,
  error: null,
};

const live = (s: RecorderState) => s.status === "recording" || s.status === "paused";

export function recorderReducer(state: RecorderState, event: RecorderEvent): RecorderState {
  switch (event.type) {
    case "START":
      return state.status === "idle" ? { ...initialRecorderState, status: "choosing" } : state;
    case "CANCEL":
      return state.status === "choosing" ? initialRecorderState : state;
    case "STREAM_READY":
      return state.status === "choosing"
        ? { ...state, status: "recording", elapsedMs: 0, noTabAudio: !event.hasDisplayAudio }
        : state;
    case "TICK": {
      if (state.status !== "recording" || event.deltaMs <= 0) return state;
      const elapsedMs = state.elapsedMs + event.deltaMs;
      if (elapsedMs >= MAX_RECORDING_MS) {
        return { ...state, status: "stopping", elapsedMs: MAX_RECORDING_MS, stopReason: "limit" };
      }
      return { ...state, elapsedMs };
    }
    case "PAUSE":
      return state.status === "recording" ? { ...state, status: "paused" } : state;
    case "RESUME":
      return state.status === "paused" ? { ...state, status: "recording" } : state;
    case "STOP":
      return live(state) ? { ...state, status: "stopping", stopReason: "user" } : state;
    case "SHARE_ENDED":
      return live(state) ? { ...state, status: "stopping", stopReason: "share-ended" } : state;
    case "RECORDER_STOPPED":
      return state.status === "stopping" ? { ...state, status: "recorded" } : state;
    case "FAIL":
      return { ...state, status: "error", error: event.message };
    case "RESET":
      return state.status === "recorded" || state.status === "error" ? initialRecorderState : state;
  }
}

export type SelfSpanEvent =
  | { type: "start"; at: number }
  | { type: "hide"; at: number }
  | { type: "show"; at: number }
  | { type: "stop"; at: number };

/**
 * Media-time spans where this tab was visible. Times are the recording clock (paused time is
 * already excluded by the caller). Returns null when the capture is a single tab, or the tab
 * never hid, because Stepwise was either never in the picture or we cannot tell.
 */
export function selfSpans(
  events: SelfSpanEvent[],
  surface: string | null | undefined,
): [number, number][] | null {
  if (surface !== "monitor" && surface !== "window") return null;
  let open: number | null = null;
  let hidden = false;
  const spans: [number, number][] = [];
  const close = (at: number) => {
    if (open !== null && at > open) spans.push([open, at]);
    open = null;
  };
  for (const event of events) {
    if (event.type === "start" || event.type === "show") {
      if (open === null) open = event.at;
    } else if (event.type === "hide") {
      hidden = true;
      close(event.at);
    } else {
      close(event.at);
    }
  }
  return hidden ? spans : null;
}

export type MediaClock = {
  start(now: number): void;
  pause(now: number): void;
  resume(now: number): void;
  /** Recording seconds at ``now``: wall time while recording, frozen while paused. */
  at(now: number): number;
};

/**
 * The clock for the span marks. It reads the time at the moment of the event, so a hidden tab, where
 * timers throttle and the UI clock only moves once per recorder chunk, still gets an exact mark.
 */
export function mediaClock(): MediaClock {
  let base = 0;
  let since: number | null = null;
  return {
    start(now) {
      base = 0;
      since = now;
    },
    pause(now) {
      if (since === null) return;
      base += now - since;
      since = null;
    },
    resume(now) {
      if (since === null) since = now;
    },
    at(now) {
      return (base + (since === null ? 0 : now - since)) / 1000;
    },
  };
}

export function formatClock(ms: number): string {
  const total = Math.floor(Math.max(0, ms) / 1000);
  const mm = String(Math.floor(total / 60)).padStart(2, "0");
  const ss = String(total % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}
