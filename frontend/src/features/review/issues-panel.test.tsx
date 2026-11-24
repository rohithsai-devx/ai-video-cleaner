import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { blockingCount, fixOutcome, issueCard, plainText } from "./issue-model";
import { IssuesPanel } from "./issues-panel";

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
};

describe("issue cards", () => {
  it("shows a time range, the step title and plain text rounded to one decimal", () => {
    expect(issueCard(issue, chapters)).toEqual({
      range: "0:10-0:24",
      step: "Open settings",
      text: "The narration runs 3.1 s past this screen.",
      blocking: true,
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

  it("renders no ids or check names, seeks on click and asks to fix", () => {
    const onSeek = vi.fn();
    const onFix = vi.fn();
    render(
      <IssuesPanel
        issues={[issue]}
        chapters={chapters}
        voice="ai"
        canFix
        onSeek={onSeek}
        onFix={onFix}
      />,
    );
    const panel = screen.getByRole("region", { name: "Problems to fix" });
    expect(panel.textContent).not.toMatch(/iss-7f3a|narration_fits_window|block:b3|3\.14/);
    expect(panel.textContent).toContain("0:10-0:24");
    fireEvent.click(screen.getByRole("button", { name: /^0:10-0:24/ }));
    expect(onSeek).toHaveBeenCalledWith(10.04);
    fireEvent.change(screen.getByLabelText("Tell the AI what to change (optional)"), {
      target: { value: "Make it shorter" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Fix with AI: 0:10-0:24" }));
    expect(onFix).toHaveBeenCalledWith(["iss-7f3a"], "Make it shorter");
    onFix.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Send to AI" }));
    expect(onFix).toHaveBeenCalledWith(["iss-7f3a"], "Make it shorter");
  });

  it("disables fixes while a fix runs; original voice changes only the cut", () => {
    render(
      <IssuesPanel
        issues={[issue]}
        chapters={chapters}
        voice="original"
        canFix={false}
        onSeek={() => undefined}
        onFix={() => undefined}
      />,
    );
    expect(screen.getByRole("button", { name: "Fix with AI: 0:10-0:24" })).toBeDisabled();
    expect(screen.getByText(/changes the cut, not the words/)).toBeInTheDocument();
  });
});

describe("issue panel copy", () => {
  it("says when nothing is wrong and sends a note with its own action", () => {
    const onFix = vi.fn();
    render(
      <IssuesPanel
        issues={[]}
        chapters={chapters}
        voice="ai"
        canFix
        onSeek={() => undefined}
        onFix={onFix}
      />,
    );
    expect(screen.getByText("No problems found.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Tell the AI what to change (optional)"), {
      target: { value: "Shorten the intro" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send to AI" }));
    expect(onFix).toHaveBeenCalledWith([], "Shorten the intro");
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
