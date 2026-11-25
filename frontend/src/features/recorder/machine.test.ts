import { describe, expect, it } from "vitest";
import {
  MAX_RECORDING_MS,
  formatClock,
  initialRecorderState,
  mediaClock,
  recorderReducer,
  selfSpans,
  type RecorderEvent,
  type RecorderState,
  type SelfSpanEvent,
} from "./machine";

function run(events: RecorderEvent[], from: RecorderState = initialRecorderState): RecorderState {
  return events.reduce(recorderReducer, from);
}

const recording = (hasDisplayAudio = true) =>
  run([{ type: "START" }, { type: "STREAM_READY", hasDisplayAudio }]);

describe("recorderReducer", () => {
  it("starts idle", () => {
    expect(initialRecorderState).toMatchObject({ status: "idle", elapsedMs: 0, noTabAudio: false });
  });

  it("goes idle -> choosing -> recording", () => {
    const s1 = recorderReducer(initialRecorderState, { type: "START" });
    expect(s1.status).toBe("choosing");
    const s2 = recorderReducer(s1, { type: "STREAM_READY", hasDisplayAudio: true });
    expect(s2).toMatchObject({ status: "recording", elapsedMs: 0, noTabAudio: false });
  });

  it("returns to idle when the share picker is cancelled", () => {
    expect(run([{ type: "START" }, { type: "CANCEL" }]).status).toBe("idle");
  });

  it("flags noTabAudio when the display stream has no audio track", () => {
    expect(recording(false).noTabAudio).toBe(true);
    expect(recording(true).noTabAudio).toBe(false);
  });

  it("counts elapsed time only while recording", () => {
    const s = run(
      [
        { type: "TICK", deltaMs: 1000 },
        { type: "PAUSE" },
        { type: "TICK", deltaMs: 5000 },
        { type: "RESUME" },
        { type: "TICK", deltaMs: 500 },
      ],
      recording(),
    );
    expect(s).toMatchObject({ status: "recording", elapsedMs: 1500 });
  });

  it("toggles recording <-> paused", () => {
    const paused = recorderReducer(recording(), { type: "PAUSE" });
    expect(paused.status).toBe("paused");
    expect(recorderReducer(paused, { type: "RESUME" }).status).toBe("recording");
  });

  it("auto-stops at 15:00 and clamps the clock", () => {
    expect(MAX_RECORDING_MS).toBe(15 * 60 * 1000);
    const s = run(
      [
        { type: "TICK", deltaMs: MAX_RECORDING_MS - 10 },
        { type: "TICK", deltaMs: 50 },
      ],
      recording(),
    );
    expect(s).toMatchObject({
      status: "stopping",
      stopReason: "limit",
      elapsedMs: MAX_RECORDING_MS,
    });
  });

  it("stops on user stop from recording or paused", () => {
    expect(recorderReducer(recording(), { type: "STOP" })).toMatchObject({
      status: "stopping",
      stopReason: "user",
    });
    const paused = recorderReducer(recording(), { type: "PAUSE" });
    expect(recorderReducer(paused, { type: "STOP" })).toMatchObject({
      status: "stopping",
      stopReason: "user",
    });
  });

  it("stops when the user ends sharing from the browser bar", () => {
    expect(recorderReducer(recording(), { type: "SHARE_ENDED" })).toMatchObject({
      status: "stopping",
      stopReason: "share-ended",
    });
  });

  it("reaches recorded after the recorder flushes", () => {
    const s = run(
      [{ type: "TICK", deltaMs: 2000 }, { type: "STOP" }, { type: "RECORDER_STOPPED" }],
      recording(),
    );
    expect(s).toMatchObject({ status: "recorded", elapsedMs: 2000 });
  });

  it("moves to error from any state and resets to idle", () => {
    const err = recorderReducer(recording(), { type: "FAIL", message: "boom" });
    expect(err).toMatchObject({ status: "error", error: "boom" });
    expect(recorderReducer(err, { type: "RESET" })).toEqual(initialRecorderState);
  });

  it("ignores events that do not apply to the current state", () => {
    expect(recorderReducer(initialRecorderState, { type: "STOP" })).toBe(initialRecorderState);
    expect(recorderReducer(initialRecorderState, { type: "TICK", deltaMs: 1000 })).toBe(
      initialRecorderState,
    );
    const stopping = recorderReducer(recording(), { type: "STOP" });
    expect(recorderReducer(stopping, { type: "TICK", deltaMs: 1000 })).toBe(stopping);
    expect(recorderReducer(stopping, { type: "SHARE_ENDED" })).toBe(stopping);
  });
});

describe("selfSpans", () => {
  const monitor = (events: SelfSpanEvent[]) => selfSpans(events, "monitor");

  it("opens at start and closes on hide, then again until stop", () => {
    expect(
      monitor([
        { type: "start", at: 0 },
        { type: "hide", at: 5 },
        { type: "show", at: 12 },
        { type: "stop", at: 17 },
      ]),
    ).toEqual([
      [0, 5],
      [12, 17],
    ]);
  });

  it("keeps the span from coming back to press Stop", () => {
    expect(
      monitor([
        { type: "start", at: 0 },
        { type: "hide", at: 5 },
        { type: "show", at: 17 },
        { type: "stop", at: 18 },
      ]),
    ).toEqual([
      [0, 5],
      [17, 18],
    ]);
  });

  it("leaves no open span when sharing ends while the tab is hidden", () => {
    expect(
      monitor([
        { type: "start", at: 0 },
        { type: "hide", at: 5 },
        { type: "stop", at: 12 },
      ]),
    ).toEqual([[0, 5]]);
  });

  it("does not count paused time while the tab is hidden", () => {
    // The pause happens between hide and show, so both events share one media time.
    expect(
      monitor([
        { type: "start", at: 0 },
        { type: "hide", at: 4 },
        { type: "show", at: 4 },
        { type: "stop", at: 9 },
      ]),
    ).toEqual([
      [0, 4],
      [4, 9],
    ]);
  });

  it("sends nothing for a tab capture", () => {
    const events: SelfSpanEvent[] = [
      { type: "start", at: 0 },
      { type: "hide", at: 5 },
      { type: "stop", at: 12 },
    ];
    expect(selfSpans(events, "browser")).toBeNull();
  });

  it("sends nothing when the tab never hid", () => {
    expect(
      monitor([
        { type: "start", at: 0 },
        { type: "stop", at: 20 },
      ]),
    ).toBeNull();
    expect(
      selfSpans(
        [
          { type: "start", at: 0 },
          { type: "hide", at: 5 },
          { type: "stop", at: 8 },
        ],
        "window",
      ),
    ).toEqual([[0, 5]]);
  });
});

describe("mediaClock", () => {
  it("reads the exact time when the tab comes back, with no tick while hidden", () => {
    const clock = mediaClock();
    clock.start(1000);
    // Hidden from 5 s: timers throttle, so nothing ticks until the tab shows again at 17.4 s.
    expect(clock.at(1000 + 5000)).toBe(5);
    expect(clock.at(1000 + 17400)).toBe(17.4);
  });

  it("leaves paused time out", () => {
    const clock = mediaClock();
    clock.start(0);
    clock.pause(4000);
    expect(clock.at(9000)).toBe(4);
    clock.resume(9000);
    expect(clock.at(10500)).toBe(5.5);
    clock.resume(11000); // a second resume is ignored
    expect(clock.at(11000)).toBe(6);
  });
});

describe("formatClock", () => {
  it("formats mm:ss", () => {
    expect(formatClock(0)).toBe("00:00");
    expect(formatClock(252_400)).toBe("04:12");
    expect(formatClock(MAX_RECORDING_MS)).toBe("15:00");
  });
});
