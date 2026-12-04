"use client";

import { Warning, X } from "@phosphor-icons/react";
import { useEffect } from "react";
import { EdButton, IconButton } from "../chrome";
import { useApplyOps } from "../state/use-draft";
import { useUiState } from "./ui-state";

/**
 * Shown when a user write was refused because the same items changed meanwhile (StaleRev with
 * conflicts). "Apply mine on top" re-sends the same ops on the latest rev; "Keep theirs" dismisses.
 */
export function ConflictBanner() {
  const [ui, setUi] = useUiState();
  const { apply, pending } = useApplyOps();
  const notice = ui.conflict;
  if (!notice) return null;

  async function applyMine() {
    if (!notice) return;
    setUi({ conflict: null });
    await apply(notice.ops).catch(() => null);
  }

  return (
    <div
      role="alert"
      aria-label="Edit conflict"
      className="flex shrink-0 flex-wrap items-center gap-2.5 border-b border-ed-warn/30 bg-ed-warn/10 px-3.5 py-2 text-[12.5px]"
    >
      <Warning size={15} weight="fill" aria-hidden="true" className="text-ed-warn" />
      <span className="min-w-0 flex-1">{notice.text}</span>
      <EdButton disabled={pending} onClick={() => void applyMine()}>
        Apply mine on top
      </EdButton>
      <EdButton onClick={() => setUi({ conflict: null })}>Keep theirs</EdButton>
    </div>
  );
}

const INTRODUCED_MS = 8000;

/** "This change introduced N issues" after a user write, with a way to open the issue list. */
export function IssuesIntroducedToast() {
  const [ui, setUi] = useUiState();
  const notice = ui.introduced;
  const noticeId = notice?.id;

  useEffect(() => {
    if (noticeId === undefined) return;
    const t = setTimeout(() => setUi({ introduced: null }), INTRODUCED_MS);
    return () => clearTimeout(t);
  }, [noticeId, setUi]);

  if (!notice) return null;
  return (
    <div
      role="status"
      className="fixed bottom-20 left-1/2 z-50 flex -translate-x-1/2 items-center gap-2 rounded-lg border border-ed-warn/40 bg-ed-raised px-3.5 py-2 text-[12.5px] text-ed-text shadow-lg"
    >
      <span className="size-2 rounded-full bg-ed-warn" aria-hidden="true" />
      This change introduced {notice.count} {notice.count === 1 ? "issue" : "issues"}
      <EdButton
        className="h-[26px] px-2 text-[12px]"
        onClick={() => setUi({ introduced: null, issuesOpen: true })}
      >
        Show issues
      </EdButton>
      <IconButton
        label="Dismiss"
        className="size-[22px]"
        onClick={() => setUi({ introduced: null })}
      >
        <X size={12} aria-hidden="true" />
      </IconButton>
    </div>
  );
}
