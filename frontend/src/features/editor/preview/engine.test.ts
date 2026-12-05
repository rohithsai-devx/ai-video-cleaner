import { describe, expect, it, vi } from "vitest";
import { testPlan } from "../timeline/fixtures";
import { PlaybackEngine, type MediaLike } from "./engine";
import type { Mixer } from "./mixer";

class FakeMedia implements MediaLike {
  currentTime = 0;
  playbackRate = 1;
  volume = 1;
  muted = false;
  paused = true;
  seeking = false;
  readyState = 4;
  style = { opacity: "" };
  play = vi.fn(() => {
    this.paused = false;
  });
  pause = vi.fn(() => {
    this.paused = true;
  });
  constructor(public url = "") {}
}

function setup(mode: "ai" | "original" | "none" = "ai", plan = testPlan) {
  let wall = 0;
  const frames: (() => void)[] = [];
  const audios: FakeMedia[] = [];
  const mixer: Mixer = {
    route: vi.fn(),
    release: vi.fn(),
    setGains: vi.fn(),
    wake: vi.fn(),
    destroy: vi.fn(),
  };
  const onTick = vi.fn();
  const onEnd = vi.fn();
  const engine = new PlaybackEngine({
    onTick,
    onEnd,
    mixer,
    now: () => wall,
    requestFrame: (cb) => frames.push(() => cb(wall)),
    cancelFrame: () => {},
    makeAudio: (url) => {
      const a = new FakeMedia(url);
      audios.push(a);
      return a;
    },
  });
  const a = new FakeMedia();
  const b = new FakeMedia();
  engine.setVideos(a, b);
  engine.setPlan(plan, mode);
  const advance = (s: number) => {
    wall += s * 1000;
    frames.shift()?.();
  };
  return { engine, a, b, audios, mixer, onTick, onEnd, advance };
}

describe("PlaybackEngine", () => {
  it("pre-seeks the first unit behind the title card and plays it at speed", () => {
    const { engine, a, b, advance } = setup();
    expect(a.currentTime).toBe(10); // c1 starts at source 10, waiting behind the title card
    engine.play(0);
    advance(2.5); // t = 2.5 → c1, 0.5s in at speed 2 → source 11
    expect(a.paused).toBe(false);
    expect(a.playbackRate).toBe(2);
    expect(a.currentTime).toBe(11);
    expect(a.style.opacity).toBe("1");
    expect(b.style.opacity).toBe("0");
    expect(b.currentTime).toBe(20); // standby waits on c2's first frame
  });

  it("holds the last frame, paused, during a hold", () => {
    const { engine, a, advance } = setup();
    engine.play(4.2);
    advance(0.1);
    expect(a.paused).toBe(true);
    expect(a.currentTime).toBeCloseTo(13.96);
  });

  it("swaps to the other element at a cut", () => {
    const { engine, a, b, advance } = setup();
    engine.play(4.4);
    advance(0.2); // t = 4.6 → c2 on element b
    expect(b.style.opacity).toBe("1");
    expect(b.paused).toBe(false);
    expect(a.style.opacity).toBe("0");
    expect(a.currentTime).toBe(30); // now waits on c3
  });

  it("plays line audio mid-way in ai mode and mutes the videos", () => {
    const { engine, a, audios, advance } = setup("ai");
    engine.play(3);
    advance(0.5);
    const line = audios.find((x) => x.url === "a1.mp3")!;
    expect(line.paused).toBe(false);
    expect(line.currentTime).toBeCloseTo(1); // started at 3.0, line starts at 2.0
    expect(a.muted).toBe(true);
    engine.pause();
    expect(line.paused).toBe(true);
  });

  it("applies each plan line's loudness gain in the browser", () => {
    const plan = {
      ...testPlan,
      lines: testPlan.lines.map((line, index) => ({ ...line, gain: index === 0 ? 2 : 1 })),
    };
    const { audios, engine, mixer } = setup("ai", plan);
    const audio = audios.find((audio) => audio.url === "a1.mp3")!;
    expect(mixer.route).toHaveBeenLastCalledWith(audio, "narration", 2);
    engine.setPlan({ ...plan, lines: plan.lines.map((line) => ({ ...line, gain: 1 })) }, "ai");
    expect(mixer.route).toHaveBeenLastCalledWith(audio, "narration", 1);
    expect(audios.filter((audio) => audio.url === "a1.mp3")).toHaveLength(1);
  });

  it("keeps the video's own audio in original mode and plays no line audio", () => {
    const { engine, a, audios, advance } = setup("original");
    engine.play(3);
    advance(0.1);
    expect(a.muted).toBe(false);
    expect(audios).toHaveLength(0);
  });

  it("holds the clock while the active video stalls", () => {
    const { engine, a, onTick, advance } = setup();
    engine.play(3);
    advance(0.1);
    a.readyState = 2;
    advance(1);
    expect(onTick).toHaveBeenLastCalledWith(expect.closeTo(3.1, 5));
  });

  it("stops at the end of the plan", () => {
    const { engine, onEnd, onTick, advance } = setup();
    engine.play(17.4);
    advance(0.5);
    expect(onTick).toHaveBeenLastCalledWith(17.5);
    expect(onEnd).toHaveBeenCalled();
    expect(engine.playing).toBe(false);
  });

  it("restarts from 0 when played at the end, and seeks while playing", () => {
    const { engine, onTick, advance } = setup();
    engine.play(17.5);
    expect(onTick).toHaveBeenLastCalledWith(0);
    engine.seek(8);
    advance(1);
    expect(onTick).toHaveBeenLastCalledWith(9);
  });
});
