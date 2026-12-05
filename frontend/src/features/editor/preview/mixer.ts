/**
 * Applies the plan's linear audio gains (`plan.audio`) to the preview's media elements: the
 * recording's own audio ("source") and the narration lines ("narration"). Gains go through Web Audio
 * GainNodes so they can exceed 1; without an AudioContext (or before the first play, when the browser
 * would refuse to start one) the element's own volume carries the gain, capped at 1.
 */

export type Channel = "source" | "narration";
export type Gains = { source: number; narration: number };

/** The part of a media element the mixer touches. */
export type Volumed = { volume: number };

/** Mixer seam for the engine (tests pass a fake). */
export type Mixer = {
  route(el: Volumed, channel: Channel, gain?: number): void;
  release(el: Volumed): void;
  setGains(gains: Gains): void;
  /** Called on play (a user gesture): starts the audio graph if it can. */
  wake(): void;
  /**
   * The engine is going away. The graph closes on the next tick unless something is routed again
   * first (React re-runs effects on the same elements, and an element captured by a closed graph
   * stays silent for good).
   */
  destroy(): void;
};

/** The parts of AudioContext the mixer uses. */
export type AudioGraph = {
  readonly state: string;
  readonly destination: unknown;
  createGain(): GainLike;
  createMediaElementSource(el: never): SourceLike;
  resume(): Promise<void>;
  close(): Promise<void>;
};
type GainLike = { gain: { value: number }; connect(dest: never): unknown };
type SourceLike = { connect(dest: never): unknown; disconnect(): void };

function defaultGraph(): AudioGraph | null {
  if (typeof window === "undefined" || typeof window.AudioContext !== "function") return null;
  try {
    return new window.AudioContext() as unknown as AudioGraph;
  } catch {
    return null;
  }
}

function safeGain(g: number): number {
  return Number.isFinite(g) && g >= 0 ? g : 1;
}

export class WebAudioMixer implements Mixer {
  /** undefined: not tried yet; null: unavailable, so element volume carries the gain. */
  private graph: AudioGraph | null | undefined = undefined;
  private nodes = new Map<Channel, GainLike>();
  private routed = new Map<Volumed, { channel: Channel; gain: number }>();
  private sources = new Map<Volumed, SourceLike>();
  private levels = new Map<Volumed, GainLike>();
  private gains: Gains = { source: 1, narration: 1 };
  private closeTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(private makeGraph: () => AudioGraph | null = defaultGraph) {}

  route(el: Volumed, channel: Channel, gain = 1) {
    this.cancelClose();
    this.routed.set(el, { channel, gain: safeGain(gain) });
    if (this.graph) this.wire(el, channel);
    this.applyTo(el);
  }

  release(el: Volumed) {
    this.routed.delete(el);
    const src = this.sources.get(el);
    if (src) {
      try {
        src.disconnect();
      } catch {
        // already disconnected
      }
      this.sources.delete(el);
    }
    this.levels.delete(el);
  }

  setGains(gains: Gains) {
    this.gains = { source: safeGain(gains.source), narration: safeGain(gains.narration) };
    for (const [channel, node] of this.nodes) node.gain.value = this.gains[channel];
    for (const el of this.routed.keys()) this.applyTo(el);
  }

  wake() {
    if (this.graph === undefined) {
      this.graph = this.makeGraph();
      if (this.graph) for (const [el, { channel }] of this.routed) this.wire(el, channel);
      for (const el of this.routed.keys()) this.applyTo(el);
    }
    const g = this.graph;
    if (g && g.state === "suspended") g.resume().catch(() => {});
  }

  destroy() {
    this.cancelClose();
    this.closeTimer = setTimeout(() => this.close(), 0);
  }

  private cancelClose() {
    if (this.closeTimer !== null) clearTimeout(this.closeTimer);
    this.closeTimer = null;
  }

  private close() {
    this.closeTimer = null;
    for (const el of [...this.routed.keys()]) this.release(el);
    this.graph?.close().catch(() => {});
    this.graph = undefined;
    this.nodes.clear();
  }

  private node(channel: Channel): GainLike | null {
    const g = this.graph;
    if (!g) return null;
    let n = this.nodes.get(channel);
    if (!n) {
      n = g.createGain();
      n.gain.value = this.gains[channel];
      n.connect(g.destination as never);
      this.nodes.set(channel, n);
    }
    return n;
  }

  private wire(el: Volumed, channel: Channel) {
    if (this.sources.has(el)) return;
    const node = this.node(channel);
    if (!node || !this.graph) return;
    try {
      const level = this.graph.createGain();
      level.gain.value = this.routed.get(el)?.gain ?? 1;
      level.connect(node as never);
      const src = this.graph.createMediaElementSource(el as never);
      src.connect(level as never);
      this.sources.set(el, src);
      this.levels.set(el, level);
    } catch {
      // Not a real media element, or already captured: element volume carries the gain.
    }
  }

  private applyTo(el: Volumed) {
    const routed = this.routed.get(el);
    if (!routed) return;
    const gain = routed.gain * this.gains[routed.channel];
    const level = this.levels.get(el);
    if (level) level.gain.value = routed.gain;
    el.volume = level ? 1 : Math.min(1, gain);
  }
}
