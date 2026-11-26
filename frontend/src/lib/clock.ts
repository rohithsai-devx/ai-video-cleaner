export function formatClock(seconds: number): string {
  const roundedSeconds = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(roundedSeconds / 60);
  const remainingSeconds = roundedSeconds % 60;
  return `${minutes}:${String(remainingSeconds).padStart(2, "0")}`;
}

export function formatLength(seconds: number): string {
  return formatClock(seconds);
}

export function formatSpan([start, end]: [number, number]): string {
  return `${formatClock(start)} to ${formatClock(end)}`;
}

/** Within this share of the original, the cleaned video reads as about the same length. */
const SAME_LENGTH_SHARE = 0.05;

export type LengthChange = { kind: "same" } | { kind: "shorter" | "longer"; by: string };

/** How the cleaned length compares to the original, honestly: it can be longer (AI voice). */
export function lengthChange(before: number, after: number): LengthChange {
  const diff = after - before;
  if (Math.abs(diff) <= Math.abs(before) * SAME_LENGTH_SHARE) return { kind: "same" };
  return { kind: diff < 0 ? "shorter" : "longer", by: formatClock(Math.abs(diff)) };
}

/** "About the same length", "x:xx shorter" or "x:xx longer". */
export function formatShorter(before: number, after: number): string {
  const change = lengthChange(before, after);
  return change.kind === "same" ? "About the same length" : `${change.by} ${change.kind}`;
}

/** A playback rate for labels: at most one decimal, so a capped 1.7333 reads "1.7". */
export function formatRate(rate: number): string {
  return String(Number(rate.toFixed(1)));
}

/** A short span of seconds for labels, at most one decimal. */
export function formatSeconds(seconds: number): string {
  return String(Number(Math.max(0, seconds).toFixed(1)));
}
