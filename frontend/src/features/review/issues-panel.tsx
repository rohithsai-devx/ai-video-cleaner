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
  /** A fix request is in flight: every fix control waits. */
  pending: boolean;
  onSeek: (time: number) => void;
  /** A card's own "Fix with AI": only that card's issue, no instruction. */
  onFix: (issueIds: string[]) => void;
  /** "Send to AI": the instruction alone. Resolves true when the request was accepted. */
  onSend: (instruction: string) => Promise<boolean>;
  /** Hides a suggestion for this version; never sent to the server. */
  onDismiss: (issueId: string) => void;
  dismissed: Set<string>;
};

export function IssuesPanel({
  issues,
  chapters,
  voice,
  canFix,
  pending,
  onSeek,
  onFix,
  onSend,
  onDismiss,
  dismissed,
}: IssuesPanelProps) {
  const [instruction, setInstruction] = useState("");
  const enabled = canFix && !pending;
  const shown = issues.filter((issue) => !dismissed.has(issue.issue_id));

  async function send() {
    // The text stays when the request fails to start, so nothing typed is lost.
    if (await onSend(instruction.trim())) setInstruction("");
  }

  return (
    <section aria-label="Problems to fix" className="mb-4 flex flex-col gap-3">
      {shown.length === 0 ? (
        <p className="m-0 text-sm text-muted">Nothing to fix.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {shown.map((issue) => {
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
                {card.parts.length > 0 ? (
                  <ul aria-label="Where this applies" className="m-0 flex list-none flex-col p-0">
                    {card.parts.map((part) => (
                      <li key={`${part.range}-${part.detail}`}>
                        <button
                          type="button"
                          onClick={() => onSeek(part.start)}
                          className="flex min-h-11 w-full flex-wrap items-center gap-2 rounded-md text-left focus-visible:outline-2 focus-visible:outline-ink"
                        >
                          <span className="font-mono text-xs tabular-nums text-muted">
                            {part.range}
                          </span>
                          <span className="text-ink">{part.detail}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : null}
                <div className="flex flex-wrap items-center gap-3">
                  <Button
                    variant="secondary"
                    aria-label={`Fix with AI: ${card.range}`}
                    disabled={!enabled}
                    onClick={() => onFix([issue.issue_id])}
                  >
                    Fix with AI
                  </Button>
                  {card.blocking ? null : (
                    <Button
                      variant="ghost"
                      aria-label={`Dismiss suggestion: ${card.range}`}
                      onClick={() => onDismiss(issue.issue_id)}
                    >
                      Dismiss
                    </Button>
                  )}
                  <span className="ml-auto text-xs text-muted">
                    {card.blocking ? "Blocks rendering" : "Suggestion"}
                  </span>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <div className="flex flex-col gap-2">
        <label htmlFor="fix-instruction" className="text-sm font-medium">
          Tell the AI what to change (optional)
        </label>
        <textarea
          id="fix-instruction"
          value={instruction}
          disabled={!enabled}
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
            disabled={!enabled || instruction.trim() === ""}
            onClick={() => void send()}
          >
            Send to AI
          </Button>
        </div>
      </div>
    </section>
  );
}
