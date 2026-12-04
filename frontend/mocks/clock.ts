/**
 * Timing for the mock layer: request latency and the timers that drive simulated background work
 * (processing, voice, renders, agent turns). Tests switch latency off and use fake timers; `resetDb`
 * cancels every pending timer so state never leaks between tests.
 */
export const mockConfig = { latency: true };

const timers = new Set<ReturnType<typeof setTimeout>>();

/** Runs `fn` after `ms`; cancelled by `cancelTimers`. */
export function later(ms: number, fn: () => void): void {
  const id = setTimeout(() => {
    timers.delete(id);
    fn();
  }, ms);
  timers.add(id);
}

export function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => later(ms, resolve));
}

export function cancelTimers(): void {
  for (const id of timers) clearTimeout(id);
  timers.clear();
}

/** Small realistic request latency (50-250 ms). */
export async function latency(): Promise<void> {
  if (!mockConfig.latency) return;
  await new Promise((r) => setTimeout(r, 50 + Math.random() * 200));
}

/** A random duration in [min, max] ms. */
export function between(min: number, max: number): number {
  return min + Math.random() * (max - min);
}

export function nowIso(): string {
  return new Date().toISOString();
}

let counter = 0;
/** A random UUID (crypto.randomUUID where available). */
export function uuid(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  counter += 1;
  return `00000000-0000-4000-8000-${String(counter).padStart(12, "0")}`;
}
