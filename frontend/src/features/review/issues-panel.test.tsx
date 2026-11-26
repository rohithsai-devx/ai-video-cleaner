import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { components } from "@/api/generated/schema";
import { describe, expect, it, vi } from "vitest";
import {
  blockingCount,
  fixOutcome,
  issueCard,
  needsYouSummary,
  plainText,
  renderDefaultLines,
} from "./issue-model";
import { IssuesPanel, type IssuesPanelProps } from "./issues-panel";

const chapters = [{ title: "Open settings", start: 8, end: 30 }];
const issue = {
  issue_id: "iss-7f3a",
  where: "block:b3",
  span: [10.04, 24.2] as [number, number],
  problem: "The narration runs 3.14159 s past this screen.",
  evidence: "est_dur=9.8312 window=6.69",
  fix: "Shorten the line.",
  source: "check" as const,
  check: "narration_fits_window",
  structural: false,
  items: [] as components["schemas"]["IssueItem"][],
};

describe("issue cards", () => {
  it("shows a time range, the step title and plain text rounded to one decimal", () => {
    expect(issueCard(issue, chapters)).toEqual({
      range: "0:10-0:24",
      step: "Open settings",
      text: "The narration runs 3.1 s past this screen.",
      blocking: true,
      parts: [],
    });
    expect(plainText("Over by 2.25 s and 1.0 s")).toBe("Over by 2.3 s and 1 s");
  });

  it("labels a problem with no moment as the whole video", () => {
    expect(issueCard({ ...issue, span: [0, 0] }, chapters).range).toBe("Whole video");
  });

  it("counts only check issues as blocking", () => {
    expect(blockingCount([issue, { ...issue, source: "reviewer" as const }])).toBe(1);
  });

  it("never blocks on a soft check finding", () => {
    const soft = { ...issue, blocking: false };
    expect(blockingCount([issue, soft, { ...issue, blocking: null }])).toBe(2);
    expect(issueCard(soft, chapters).blocking).toBe(false);
  });

  it("renders no ids or check names, seeks on click and fixes only that card (B2-1)", () => {
    const onSeek = vi.fn();
    const onFix = vi.fn();
    renderPanel({ onSeek, onFix });
    const panel = screen.getByRole("region", { name: "Problems to fix" });
    expect(panel.textContent).not.toMatch(/iss-7f3a|narration_fits_window|block:b3|3\.14/);
    expect(panel.textContent).toContain("0:10-0:24");
    expect(panel.textContent).toContain("Blocks rendering");
    fireEvent.click(screen.getByRole("button", { name: /^0:10-0:24/ }));
    expect(onSeek).toHaveBeenCalledWith(10.04);
    fireEvent.change(screen.getByLabelText("Tell the AI what to change (optional)"), {
      target: { value: "Make it shorter" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Fix with AI: 0:10-0:24" }));
    expect(onFix).toHaveBeenCalledWith(["iss-7f3a"]);
  });

  it("disables fixes while a fix runs or a request is pending; original voice changes only the cut", () => {
    const { rerender } = renderPanel({ voice: "original", canFix: false });
    expect(screen.getByRole("button", { name: "Fix with AI: 0:10-0:24" })).toBeDisabled();
    expect(screen.getByText(/changes the cut, not the words/)).toBeInTheDocument();
    rerender(<IssuesPanel {...panelProps({ pending: true })} />);
    expect(screen.getByRole("button", { name: "Fix with AI: 0:10-0:24" })).toBeDisabled();
  });
});

const soft = {
  ...issue,
  issue_id: "iss-soft",
  span: [30, 32] as [number, number],
  blocking: false,
};

function panelProps(overrides: Partial<IssuesPanelProps> = {}): IssuesPanelProps {
  return {
    issues: [issue],
    chapters,
    voice: "ai",
    canFix: true,
    pending: false,
    onSeek: () => undefined,
    onFix: () => undefined,
    onSend: async () => true,
    onDismiss: () => undefined,
    dismissed: new Set(),
    ...overrides,
  };
}

function renderPanel(overrides: Partial<IssuesPanelProps> = {}) {
  return render(<IssuesPanel {...panelProps(overrides)} />);
}

describe("issue panel copy", () => {
  it("sends the instruction alone and clears it once accepted, keeps it when not (B2-1)", async () => {
    const onSend = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    renderPanel({ issues: [], onSend });
    expect(screen.getByText("Nothing to fix.")).toBeInTheDocument();
    const box = screen.getByLabelText("Tell the AI what to change (optional)");
    fireEvent.change(box, { target: { value: " Shorten the intro " } });
    fireEvent.click(screen.getByRole("button", { name: "Send to AI" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Shorten the intro"));
    expect(box).toHaveValue(" Shorten the intro ");
    fireEvent.click(screen.getByRole("button", { name: "Send to AI" }));
    await waitFor(() => expect(box).toHaveValue(""));
  });

  it("labels suggestions, dismisses them and hides a dismissed one without changing counts (B2-2)", () => {
    const onDismiss = vi.fn();
    const { rerender } = renderPanel({ issues: [issue, soft], onDismiss });
    expect(screen.getByText("Suggestion")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Dismiss suggestion: 0:10-0:24" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss suggestion: 0:30-0:32" }));
    expect(onDismiss).toHaveBeenCalledWith("iss-soft");

    rerender(<IssuesPanel {...panelProps({ issues: [soft], dismissed: new Set(["iss-soft"]) })} />);
    expect(screen.queryByText("Suggestion")).toBeNull();
    expect(screen.getByText("Nothing to fix.")).toBeInTheDocument();
    expect(needsYouSummary({ issues: [issue, soft], spots: [] }).suggestions).toBe(1);
  });
});

describe("grouped key-term card (U6)", () => {
  const keyTerms = {
    ...issue,
    issue_id: "iss-terms",
    where: "script",
    span: [0, 40] as [number, number],
    problem: "Some parts of the narration drop terms the speaker said or the screen shows.",
    check: "key_terms_kept",
    blocking: false,
    items: [
      { where: "b3", span: [26, 31] as [number, number], detail: "Acme Cloud" },
      { where: "b1", span: [0, 10] as [number, number], detail: "Billing, Invoices" },
      { where: "b5", span: [37, 40] as [number, number], detail: "Export" },
    ],
  };

  it("renders one card that lists each block it applies to, and seeks to each", () => {
    const onSeek = vi.fn();
    const onFix = vi.fn();
    renderPanel({ issues: [keyTerms], onSeek, onFix });
    expect(screen.getAllByRole("button", { name: /^Fix with AI/ })).toHaveLength(1);
    const where = screen.getByRole("list", { name: "Where this applies" });
    expect([...where.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "0:00-0:10Billing, Invoices",
      "0:26-0:31Acme Cloud",
      "0:37-0:40Export",
    ]);
    expect(where.textContent).not.toMatch(/b1|b3|b5|key_terms_kept/);
    fireEvent.click(screen.getByRole("button", { name: /^0:26-0:31/ }));
    expect(onSeek).toHaveBeenCalledWith(26);
    fireEvent.click(screen.getByRole("button", { name: /^Fix with AI/ }));
    expect(onFix).toHaveBeenCalledWith(["iss-terms"]);
    expect(screen.getByText("Suggestion")).toBeInTheDocument();
  });
});

describe("needs-you summary", () => {
  it("matches the API's A1-6 case in card units (B2-3)", () => {
    const spots = [
      { spot_id: "s1", chosen_fix_id: null },
      { spot_id: "s2", chosen_fix_id: "fix-a" },
    ];
    expect(
      needsYouSummary({ issues: [issue, soft, { ...issue, source: "reviewer" as const }], spots }),
    ).toEqual({ blocking: 1, questions: 1, suggestions: 2 });
    expect(needsYouSummary({ issues: [], spots, choices: { s1: "fix-b" } }).questions).toBe(0);
  });

  it("names the server's default for each open spot in the render dialog (B2-6)", () => {
    const fixes = [{ fix_id: "f1", label: "Keep the second take", patch: {} }];
    const spot = { spot_id: "s1", span: [42, 44] as [number, number], question: "Which?", fixes };
    expect(
      renderDefaultLines([
        { ...spot, default_fix_id: "f1" },
        { ...spot, spot_id: "s2", span: [70, 71], default_fix_id: null },
        { ...spot, spot_id: "s3", chosen_fix_id: "f1" },
      ] as components["schemas"]["Spot"][]),
    ).toEqual([
      "At 0:42 the AI will choose: Keep the second take",
      "At 1:10 the AI will leave it as is",
    ]);
  });
});

describe("fix outcome", () => {
  it("waits while fixing, lands on a newer version, and fails plainly otherwise", () => {
    expect(fixOutcome({ base: 3, status: "fixing", version: 3 })).toBe("pending");
    expect(fixOutcome({ base: 3, status: "awaiting_review", version: 4 })).toBe("landed");
    expect(fixOutcome({ base: 3, status: "awaiting_review", version: 3 })).toBe("failed");
    expect(fixOutcome({ base: 3, status: "failed", version: 3 })).toBe("failed");
  });
});
