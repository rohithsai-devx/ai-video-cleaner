import { describe, expect, it, vi } from "vitest";
import { WebAudioMixer, type AudioGraph, type Volumed } from "./mixer";

describe("WebAudioMixer", () => {
  it("uses a dedicated WebAudio gain for levels above the element volume limit", () => {
    let volume = 1;
    const el: Volumed = {
      get volume() {
        return volume;
      },
      set volume(value: number) {
        if (value > 1) throw new RangeError("volume must be at most 1");
        volume = value;
      },
    };
    const nodes: { gain: { value: number }; connect: ReturnType<typeof vi.fn> }[] = [];
    const source = { connect: vi.fn(), disconnect: vi.fn() };
    const graph: AudioGraph = {
      state: "running",
      destination: {},
      createGain: vi.fn(() => {
        const node = { gain: { value: 1 }, connect: vi.fn() };
        nodes.push(node);
        return node;
      }),
      createMediaElementSource: vi.fn(() => source),
      resume: vi.fn(async () => {}),
      close: vi.fn(async () => {}),
    };
    const mixer = new WebAudioMixer(() => graph);

    mixer.route(el, "narration", 2);
    mixer.wake();

    expect(el.volume).toBe(1);
    expect(nodes).toHaveLength(2);
    expect(nodes[1].gain.value).toBe(2);
    expect(source.connect).toHaveBeenCalledWith(nodes[1]);
  });
});
