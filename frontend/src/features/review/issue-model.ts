import type { components } from "@/api/generated/schema";
import { formatClock } from "@/lib/clock";

export type Issue = components["schemas"]["Issue"];
type ChapterLike = { title: string; start: number; end: number };

export type IssueCard = {
  /** "0:10-0:24", or "Whole video" when the problem has no moment */
  range: string;
  step: string | null;
  text: string;
  /** Check issues block rendering; reviewer and user notes are advice. */
  blocking: boolean;
};

/** Numbers in the problem text read with at most one decimal ("3.14159 s" → "3.1 s"). */
export function plainText(text: string): string {
  return text.replace(/\d+\.\d+/g, (number) => String(Number(Number(number).toFixed(1))));
}

export function issueCard(issue: Issue, chapters: ChapterLike[]): IssueCard {
  const [start, end] = issue.span;
  const step = chapters.find((chapter) => start >= chapter.start && start < chapter.end);
  return {
    // A problem with no moment (e.g. a cleanup option) is about the whole video.
    range: end > start ? `${formatClock(start)}-${formatClock(end)}` : "Whole video",
    step: step?.title ?? null,
    text: plainText(issue.problem),
    blocking: issue.source === "check",
  };
}

export function blockingCount(issues: Issue[]): number {
  return issues.filter((issue) => issue.source === "check").length;
}

/** "1 problem blocks rendering" / "2 problems block rendering". */
export function blockingMessage(count: number): string {
  return count === 1 ? "1 problem blocks rendering" : `${count} problems block rendering`;
}

/**
 * Where a Fix with AI stands once the run is polled: still `fixing`, landed on a newer version,
 * or failed (the run left `fixing` without a new version).
 */
export function fixOutcome({
  base,
  status,
  version,
}: {
  base: number;
  status: string | undefined;
  version: number | undefined;
}): "pending" | "landed" | "failed" {
  if (status === "fixing") return "pending";
  if (version !== undefined && version > base) return "landed";
  return "failed";
}
