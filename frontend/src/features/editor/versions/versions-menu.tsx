"use client";

import { CaretDown, GitBranch, Robot, User } from "@phosphor-icons/react";
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { cx } from "@/ui/cx";
import { useEditor } from "../state/editor-store";
import { useDraft, useVersions } from "../state/use-draft";
import { layoutVersionTree, relativeTime, summaryText, type TreeRow } from "./version-tree";

const LANE = 14;
const DOT_Y = 15; // px from the row top to the dot's centre

/** The versions dropdown (design §10, D2): what is on screen, and the version tree to open. */
export function VersionsMenu() {
  const { view, openVersion, backToDraft } = useEditor();
  const draft = useDraft();
  const versions = useVersions();
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const list = useMemo(() => versions.data ?? [], [versions.data]);
  const baseId = draft.data?.base_version_id ?? null;
  const viewingId = view.kind === "version" ? view.versionId : null;
  const rows = useMemo(() => layoutVersionTree(list, baseId), [list, baseId]);
  const lanes = rows.reduce((m, r) => Math.max(m, r.depth), 0) + 1;

  const shownId = viewingId ?? baseId;
  const shown = list.find((v) => v.id === shownId);
  const dirty = view.kind === "draft" && Boolean(draft.data?.dirty);

  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const items = menu.current?.querySelectorAll<HTMLElement>('[role="menuitem"]');
    const start = menu.current?.querySelector<HTMLElement>('[aria-current="true"]') ?? items?.[0];
    start?.focus();
  }, [open]);

  function close(refocus: boolean) {
    setOpen(false);
    if (refocus) button.current?.focus();
  }

  function pick(id: string) {
    close(true);
    if (viewingId === id) return;
    if (viewingId !== null && id === baseId) backToDraft();
    else if (viewingId === null && id === baseId && !dirty)
      return; // already on screen
    else openVersion(id);
  }

  function onMenuKey(e: KeyboardEvent<HTMLDivElement>) {
    const items = [...(menu.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    const go = (n: number) => {
      e.preventDefault();
      items[(n + items.length) % items.length]?.focus();
    };
    if (e.key === "ArrowDown") go(i + 1);
    else if (e.key === "ArrowUp") go(i - 1);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(items.length - 1);
    else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close(true);
    } else if (e.key === "Tab") close(false);
  }

  return (
    <div ref={wrap} className="relative">
      <button
        ref={button}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" && !open) {
            e.preventDefault();
            setOpen(true);
          }
        }}
        className="flex h-[30px] max-w-[280px] items-center gap-1.5 rounded-lg border border-ed-line2 bg-ed-panel px-2.5 text-[12.5px] text-ed-text transition-colors hover:bg-ed-hover"
      >
        <GitBranch size={14} aria-hidden="true" className="shrink-0 text-ed-muted" />
        {shown ? (
          <>
            <span className="rounded bg-ed-accent/15 px-1.5 font-mono text-[11px] text-ed-accent2">
              v{shown.n}
            </span>
            <span className="truncate">{shown.name}</span>
          </>
        ) : (
          <span className="truncate">{viewingId ? "Version" : "Draft"}</span>
        )}
        {dirty ? <span className="text-[11.5px] text-ed-dim">· edited</span> : null}
        <CaretDown size={12} aria-hidden="true" className="shrink-0 text-ed-dim" />
        <span className="sr-only">, versions</span>
      </button>
      {open ? (
        <div
          ref={menu}
          id={menuId}
          role="menu"
          aria-label="Versions"
          onKeyDown={onMenuKey}
          className="absolute left-0 top-[38px] z-50 w-[360px] rounded-xl border border-ed-line2 bg-ed-raised p-1.5 shadow-2xl"
        >
          <div className="flex items-center justify-between px-2 pb-2 pt-1.5 text-[11px] uppercase tracking-[0.06em] text-ed-muted">
            <span>Versions</span>
            <span className="normal-case tracking-normal">{list.length} saved</span>
          </div>
          <div className="max-h-[min(420px,60dvh)] overflow-y-auto">
            {versions.isPending ? (
              <p className="m-0 px-2 py-2 text-ed-dim">Loading…</p>
            ) : versions.isError ? (
              <p className="m-0 px-2 py-2 text-ed-danger">Could not load versions.</p>
            ) : rows.length === 0 ? (
              <p className="m-0 px-2 py-2 text-ed-dim">No saved versions yet.</p>
            ) : (
              rows.map((row) => (
                <VersionRow
                  key={row.item.id}
                  row={row}
                  lanes={lanes}
                  isBase={row.item.id === baseId}
                  isViewing={row.item.id === shownId}
                  onPick={() => pick(row.item.id)}
                />
              ))
            )}
          </div>
          <div className="mt-1 border-t border-ed-line px-2 pb-1 pt-2 text-[11.5px] text-ed-dim">
            Open a version to preview it. Restoring never deletes anything.
          </div>
        </div>
      ) : null}
    </div>
  );
}

function VersionRow({
  row,
  lanes,
  isBase,
  isViewing,
  onPick,
}: {
  row: TreeRow;
  lanes: number;
  isBase: boolean;
  isViewing: boolean;
  onPick: () => void;
}) {
  const v = row.item;
  const x = (lane: number) => lane * LANE + LANE / 2 - 1;
  const AuthorIcon = v.author === "agent" ? Robot : User;
  return (
    <button
      type="button"
      role="menuitem"
      tabIndex={-1}
      aria-current={isViewing ? "true" : undefined}
      onClick={onPick}
      className={cx(
        "flex w-full gap-2.5 rounded-lg px-2 py-2 text-left outline-none transition-colors hover:bg-ed-hover focus-visible:bg-ed-hover focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ed-accent",
        isViewing && "bg-ed-accent/10",
      )}
    >
      <span
        aria-hidden="true"
        className="relative -my-2 shrink-0 self-stretch"
        style={{ width: lanes * LANE }}
      >
        {row.through.map((lane) => (
          <span
            key={lane}
            className="absolute inset-y-0 w-0.5 bg-ed-line2"
            style={{ left: x(lane) }}
          />
        ))}
        {row.lineAbove ? (
          <span
            className="absolute top-0 w-0.5 bg-ed-line2"
            style={{ left: x(row.depth), height: DOT_Y }}
          />
        ) : null}
        {row.lineBelow ? (
          <span
            className="absolute bottom-0 w-0.5 bg-ed-line2"
            style={{ left: x(row.depth), top: DOT_Y }}
          />
        ) : null}
        {row.fork ? (
          <span
            className="absolute rounded-bl-lg border-b-2 border-l-2 border-ed-line2"
            style={{ left: x(row.depth - 1), top: 0, width: LANE - 3, height: DOT_Y + 1 }}
          />
        ) : null}
        <span
          className={cx(
            "absolute size-2.5 rounded-full border-2",
            isBase
              ? "border-ed-ok bg-ed-ok shadow-[0_0_0_4px_rgb(95_211_154/0.15)]"
              : "border-ed-muted bg-ed-raised",
          )}
          style={{ left: x(row.depth) - 4, top: DOT_Y - 5 }}
        />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span className="font-mono text-[10.5px] text-ed-muted">v{v.n}</span>
          <span className="truncate font-medium">{v.name}</span>
          {isBase ? (
            <span className="rounded border border-ed-ok/40 px-1 text-[10px] text-ed-ok">
              current
            </span>
          ) : null}
        </span>
        <span className="flex items-center gap-1 text-[11.5px] text-ed-dim">
          <AuthorIcon size={11} aria-hidden="true" />
          <span>{v.author === "agent" ? "Agent" : "You"}</span>
          <span>· {relativeTime(v.created_at)}</span>
        </span>
        <span className="block truncate text-[11.5px] text-ed-muted">
          {summaryText(v.summary, v.parent_id === null)}
        </span>
      </span>
    </button>
  );
}
