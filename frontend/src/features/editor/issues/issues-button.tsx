"use client";

import { Info, Warning, WarningCircle, X } from "@phosphor-icons/react";
import { useEffect, useRef, useState } from "react";
import type { EditDocView, Issue, Op } from "@/api/types";
import { cx } from "@/ui/cx";
import { EdButton, IconButton } from "../chrome";
import { useEditor } from "../state/editor-store";
import { useApplyOps, useDraft, useEditorDoc, type ApplyResult } from "../state/use-draft";
import { describeItem, itemKind, joinNames, sameIssue, worstSeverity } from "./describe";
import { useUiState } from "./ui-state";

const TONE: Record<Issue["severity"], string> = {
  error: "text-ed-danger",
  warning: "text-ed-warn",
  info: "text-ed-accent2",
};

const CHIP: Record<Issue["severity"], string> = {
  error: "border-ed-danger/50 bg-ed-danger/10 text-ed-danger",
  warning: "border-ed-warn/50 bg-ed-warn/10 text-ed-warn",
  info: "border-ed-line2 bg-ed-panel text-ed-muted",
};

function SeverityIcon({ severity }: { severity: Issue["severity"] }) {
  const Icon = severity === "error" ? WarningCircle : severity === "warning" ? Warning : Info;
  return (
    <Icon
      size={15}
      weight="fill"
      aria-label={severity}
      className={cx("mt-px shrink-0", TONE[severity])}
    />
  );
}

/**
 * Top-bar issue count (design §9): the draft's current issues from the API, coloured by the worst
 * severity, hidden when there are none. Opens the issue list.
 */
export function IssuesButton() {
  const draft = useDraft();
  const [ui, setUi] = useUiState();
  const wrap = useRef<HTMLDivElement>(null);
  const issues = draft.data?.issues ?? [];
  const worst = worstSeverity(issues);
  const open = ui.issuesOpen && issues.length > 0;

  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      if (wrap.current && !wrap.current.contains(e.target as Node)) setUi({ issuesOpen: false });
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setUi({ issuesOpen: false });
    }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, setUi]);

  if (!worst) return null;
  const label = `${issues.length} ${issues.length === 1 ? "issue" : "issues"}`;
  return (
    <div ref={wrap} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setUi({ issuesOpen: !open })}
        className={cx(
          "inline-flex h-[30px] items-center gap-1.5 rounded-lg border px-2.5 text-[12.5px] font-medium",
          CHIP[worst],
        )}
      >
        <SeverityIcon severity={worst} />
        {label}
      </button>
      {open ? <IssuesList issues={issues} onClose={() => setUi({ issuesOpen: false })} /> : null}
    </div>
  );
}

/** The issue list: each issue can be shown in the editor, and fixed (or previewed) when it has a fix. */
export function IssuesList({ issues, onClose }: { issues: Issue[]; onClose: () => void }) {
  const editor = useEditorDoc();
  const readOnly = editor.data?.readOnly ?? false;
  return (
    <div
      role="dialog"
      aria-label="Issues"
      className="absolute right-0 top-[calc(100%+6px)] z-40 flex max-h-[420px] w-[360px] flex-col overflow-hidden rounded-xl border border-ed-line2 bg-ed-raised shadow-2xl"
    >
      <div className="flex h-10 items-center justify-between border-b border-ed-line px-3 font-semibold">
        Issues in the draft
        <IconButton label="Close issues" onClick={onClose}>
          <X size={14} aria-hidden="true" />
        </IconButton>
      </div>
      {readOnly ? (
        <p className="m-0 border-b border-ed-line px-3 py-2 text-[12px] text-ed-dim">
          You are viewing a saved version. Go back to the draft to fix issues.
        </p>
      ) : null}
      <ul aria-label="Issue list" className="m-0 min-h-0 flex-1 list-none overflow-y-auto p-0">
        {issues.map((issue) => (
          <IssueRow
            key={`${issue.rule}:${issue.ids.join(",")}`}
            issue={issue}
            readOnly={readOnly}
            doc={editor.data?.doc ?? null}
            onShown={onClose}
          />
        ))}
      </ul>
    </div>
  );
}

type PreviewState =
  { kind: "loading" } | { kind: "done"; text: string } | { kind: "error"; text: string };

/** "Changes Clip 3 · fixes this · introduces 0 new issues" from a dry run's result. */
export function previewText(
  issue: Issue,
  result: Extract<ApplyResult, { ok: true }>,
  doc: EditDocView | null,
): string {
  const changed = result.changed.length
    ? `Changes ${joinNames(result.changed.map((id) => describeItem([doc], id)))}`
    : "Changes nothing";
  const remaining = [...result.issues.introduced, ...result.issues.existing];
  const fixes = remaining.some((i) => sameIssue(i, issue)) ? "does not fix this" : "fixes this";
  const n = result.issues.introduced.length;
  return `${changed} · ${fixes} · introduces ${n} new ${n === 1 ? "issue" : "issues"}`;
}

function IssueRow({
  issue,
  readOnly,
  doc,
  onShown,
}: {
  issue: Issue;
  readOnly: boolean;
  doc: EditDocView | null;
  onShown: () => void;
}) {
  const { playhead, select } = useEditor();
  const { apply, pending } = useApplyOps();
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const fix = issue.fix as Op[] | null;

  function show() {
    if (issue.out) {
      playhead.setPlaying(false);
      playhead.seek(issue.out[0]);
    }
    const id = issue.ids[0];
    const kind = id ? itemKind(doc, id) : null;
    if (id && kind) select({ kind, id });
    onShown();
  }

  async function runPreview(ops: Op[]) {
    setPreview({ kind: "loading" });
    const r = await apply(ops, { dryRun: true }).catch(() => null);
    if (!r) setPreview({ kind: "error", text: "Could not reach the server." });
    else if (!r.ok) setPreview({ kind: "error", text: r.message });
    else setPreview({ kind: "done", text: previewText(issue, r, doc) });
  }

  async function runFix(ops: Op[]) {
    const r = await apply(ops).catch(() => null);
    if (r?.ok) setPreview(null);
  }

  const reason = "Fixes change the draft; go back to it to apply one.";
  return (
    <li className="flex gap-2.5 border-b border-ed-line px-3 py-2.5 last:border-b-0">
      <SeverityIcon severity={issue.severity} />
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <span className="text-[12.5px] text-ed-text">{issue.message}</span>
        <div className="flex flex-wrap gap-1.5">
          <EdButton className="h-[26px] px-2 text-[12px]" onClick={show}>
            Show
          </EdButton>
          {fix?.length ? (
            <>
              <EdButton
                className="h-[26px] px-2 text-[12px]"
                disabled={readOnly || preview?.kind === "loading"}
                title={readOnly ? reason : undefined}
                onClick={() => void runPreview(fix)}
              >
                Preview
              </EdButton>
              <EdButton
                tone="accent"
                className="h-[26px] px-2 text-[12px]"
                disabled={readOnly || pending}
                title={readOnly ? reason : undefined}
                onClick={() => void runFix(fix)}
              >
                Fix
              </EdButton>
            </>
          ) : null}
        </div>
        {preview ? (
          <p
            role="status"
            className={cx(
              "m-0 text-[12px]",
              preview.kind === "error" ? "text-ed-danger" : "text-ed-muted",
            )}
          >
            {preview.kind === "loading" ? "Checking what this fix would do…" : preview.text}
          </p>
        ) : null}
      </div>
    </li>
  );
}
