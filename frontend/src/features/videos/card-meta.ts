import type { Video } from "@/api/types";

const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 24 * 3600],
  ["month", 30 * 24 * 3600],
  ["week", 7 * 24 * 3600],
  ["day", 24 * 3600],
  ["hour", 3600],
  ["minute", 60],
];

/** "just now", "5 minutes ago", "yesterday", "3 weeks ago". */
export function relativeTime(iso: string, now: Date): string {
  const seconds = Math.round((new Date(iso).getTime() - now.getTime()) / 1000);
  if (!Number.isFinite(seconds)) return "";
  if (Math.abs(seconds) < 60) return "just now";
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return rtf.format(Math.trunc(seconds / size), unit);
  }
  return "just now";
}

/** The card's secondary line: saved version (when any) and when it last changed. */
export function cardMeta(video: Pick<Video, "head_version_n" | "updated_at">, now: Date): string {
  const parts: string[] = [];
  if (video.head_version_n != null) parts.push(`v${video.head_version_n}`);
  const when = relativeTime(video.updated_at, now);
  if (when) parts.push(`Updated ${when}`);
  return parts.join(" · ");
}
