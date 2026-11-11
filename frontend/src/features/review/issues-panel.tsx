"use client";

import { useState } from "react";
import { Button } from "@/ui/button";
import { issueCard, type Issue } from "./issue-model";

export type IssuesPanelProps = {
  issues: Issue[];
  chapters: { title: string; start: number; end: number }[];
  /** The run's voice: in original voice a fix changes the cut, never the words. */
  voice: "ai" | "original";
  canFix: boolean;
  onSeek: (time: number) => void;
  onFix: (issueIds: string[], instruction: string) => void;
};

export function IssuesPanel({ issues, chapters, voice, canFix, onSeek, onFix }: IssuesPanelProps) {
  const [instruction, setInstruction] = useState("");
  const fix = (ids: string[]) => onFix(ids, instruction.trim());

  return (
    <section aria-label="Problems to fix" className="mb-4 flex flex-col gap-3">
      {issues.length === 0 ? <p className="m-0 text-sm text-muted">No problems found.</p> : null}
      {issues.length > 0 ? (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {issues.map((issue) => {
            const card = issueCard(issue, chapters);
            return (
              <li
                key={issue.issue_id}
                className="flex flex-col gap-2 rounded-xl border border-line p-3 text-sm"
              >
                <button
                  type="button"
                  onClick={() => onSeek(issue.span[0])}
                  className="flex min-h-11 flex-col items-start gap-1 rounded-md text-left focus-visible:outline-2 focus-visible:outline-ink"
                >
                  <span className="flex flex-wrap items-center gap-2 text-xs text-muted">
                    <span className="font-mono tabular-nums">{card.range}</span>
                    {card.step ? <span>· {card.step}</span> : null}
                  </span>
                  <span className="text-ink">{card.text}</span>
                </button>
                <div className="flex items-center justify-between gap-3">
                  <Button
                    variant="secondary"
                    aria-label={`Fix with AI: ${card.range}`}
                    disabled={!canFix}
                    onClick={() => fix([issue.issue_id])}
                  >
                    Fix with AI
                  </Button>
                  <span className="text-xs text-muted">
                    {card.blocking ? "Blocks rendering" : "Suggestion"}
                  </span>
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}
      <div className="flex flex-col gap-2">
        <label htmlFor="fix-instruction" className="text-sm font-medium">
          Tell the AI what to change (optional)
        </label>
        <textarea
          id="fix-instruction"
          value={instruction}
          disabled={!canFix}
          onChange={(event) => setInstruction(event.currentTarget.value)}
          rows={2}
          className="w-full rounded-xl border border-line bg-surface px-3 py-2 text-sm"
        />
        {voice === "original" ? (
          <p className="m-0 text-xs text-muted">
            With your own voice, Fix with AI changes the cut, not the words.
          </p>
        ) : null}
        <div>
          <Button
            variant="secondary"
            disabled={!canFix || instruction.trim() === ""}
            onClick={() => fix(issues.map((issue) => issue.issue_id))}
          >
            Send to AI
          </Button>
        </div>
      </div>
    </section>
  );
}
