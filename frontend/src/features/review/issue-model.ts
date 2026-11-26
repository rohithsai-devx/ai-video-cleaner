import type { components } from "@/api/generated/schema";
import { formatClock } from "@/lib/clock";

export type Issue = components["schemas"]["Issue"];
type ChapterLike = { title: string; start: number; end: number };

export type IssueCard = {
  /** "0:10-0:24", or "Whole video" when the problem has no moment */
  range: string;
  step: string | null;
  text: string;
  /** Check issues block rendering unless marked soft (`blocking: false`); reviewer and user notes are advice. */
  blocking: boolean;
  /** A grouped card (one per run, e.g. key terms): each place it applies to, in time order. */
  parts: { range: string; start: number; detail: string }[];
};

function clockRange(start: number, end: number): string {
  return `${formatClock(start)}-${formatClock(end)}`;
}

/** Numbers in the problem text read with at most one decimal ("3.14159 s" → "3.1 s"). */
export function plainText(text: string): string {
  return text.replace(/\d+\.\d+/g, (number) => String(Number(Number(number).toFixed(1))));
}

function blocks(issue: Issue): boolean {
  return issue.source === "check" && issue.blocking !== false;
}

export function issueCard(issue: Issue, chapters: ChapterLike[]): IssueCard {
  const [start, end] = issue.span;
  const step = chapters.find((chapter) => start >= chapter.start && start < chapter.end);
  return {
    // A problem with no moment (e.g. a cleanup option) is about the whole video.
    range: end > start ? clockRange(start, end) : "Whole video",
    step: step?.title ?? null,
    text: plainText(issue.problem),
    blocking: blocks(issue),
    parts: [...(issue.items ?? [])]
      .sort((a, b) => a.span[0] - b.span[0])
      .map((item) => ({
        range: clockRange(item.span[0], item.span[1]),
        start: item.span[0],
        detail: plainText(item.detail),
      })),
  };
}

export function blockingCount(issues: Issue[]): number {
  return issues.filter(blocks).length;
}

type SpotLike = Pick<components["schemas"]["Spot"], "spot_id" | "chosen_fix_id">;
export type NeedsYouSummary = components["schemas"]["NeedsYouSummary"];

/**
 * What the review asks of the viewer, in card units (the API's `needs_you_summary`): blocking
 * check cards, spots with no answer yet (saved or in the draft's `choices`), and every other card
 * as a suggestion. Dismissing a suggestion only hides it, so it never changes these counts.
 */
export function needsYouSummary({
  issues,
  spots,
  choices = {},
}: {
  issues: Issue[];
  spots: SpotLike[];
  choices?: Record<string, string | undefined>;
}): NeedsYouSummary {
  const blocking = blockingCount(issues);
  return {
    blocking,
    questions: spots.filter((spot) => !spot.chosen_fix_id && !choices[spot.spot_id]).length,
    suggestions: issues.length - blocking,
  };
}

/**
 * The render dialog's line per unanswered spot: what the server will pick (`default_fix_id`)
 * when the viewer renders without answering.
 */
export function renderDefaultLines(
  spots: components["schemas"]["Spot"][],
  choices: Record<string, string | undefined> = {},
): string[] {
  return spots
    .filter((spot) => !spot.chosen_fix_id && !choices[spot.spot_id])
    .map((spot) => {
      const at = `At ${formatClock(spot.span[0])}`;
      const fix = spot.fixes.find((item) => item.fix_id === spot.default_fix_id);
      return fix ? `${at} the AI will choose: ${fix.label}` : `${at} the AI will leave it as is`;
    });
}

/** "1 problem blocks rendering" / "2 problems block rendering". */
export function blockingMessage(count: number): string {
  return count === 1 ? "1 problem blocks rendering" : `${count} problems block rendering`;
}

/** The trust rule refusal: plain words only, never the field paths the backend names. */
const TRUST_REFUSAL =
  "These edits change something that cannot be edited in review. Your changes are still here.";

/**
 * Why a save was refused (422): open issues keep the backend's message (it already points at the
 * cards), the trust rule's field paths are never shown, anything else stays generic. The draft
 * is kept in every case; only the words change.
 */
export function refusedSaveMessage(detail: unknown): string {
  if (typeof detail === "object" && detail !== null && !Array.isArray(detail)) {
    const { code, message } = detail as { code?: unknown; message?: unknown };
    if (code === "open_issues" && typeof message === "string" && message !== "") {
      return message;
    }
  }
  return typeof detail === "string"
    ? TRUST_REFUSAL
    : "These edits could not be saved. Your changes are still here.";
}

/** The render button names its one blocking reason, in this order; null when it can render. */
export function renderBlockedReason({
  saving,
  rendering,
  fixing,
  dirty,
  blocking,
}: {
  saving: boolean;
  rendering: boolean;
  fixing: boolean;
  dirty: boolean;
  blocking: number;
}): string | null {
  if (saving) return "Saving is in progress. Rendering waits until it finishes.";
  if (rendering) return "Rendering is starting. Editing waits until it finishes.";
  if (fixing) return "Fix with AI is running. Rendering waits until the fix lands.";
  if (dirty) return "Save your edits to render this version.";
  if (blocking > 0)
    return `${blockingMessage(blocking)}. Fix ${blocking === 1 ? "it" : "them"} from the cards under Needs you.`;
  return null;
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
