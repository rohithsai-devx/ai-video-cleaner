"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { ItemKind, Mention } from "@/api/types";
import { Playhead, usePlayheadState } from "./playhead";

export type PanelId = "script" | "media" | "voice" | "captions" | "style";

/** What the user has picked in the editor. `range` is in output seconds. */
export type Selection =
  { kind: ItemKind; id: string } | { kind: "range"; out: [number, number] } | null;

/** Where the agent points the user (a `ui_focus` chat event): an output time and items to select. */
export type FocusTarget = { out_t: number; selection?: { kind: ItemKind; ids: string[] } | null };

/** Draft = the editable working copy; version = a saved version opened read-only. */
export type ViewMode = { kind: "draft" } | { kind: "version"; versionId: string };

export type Toast = { id: number; text: string; tone: "info" | "success" | "error" };

type EditorContextValue = {
  videoId: string;
  panel: PanelId | null;
  setPanel: (panel: PanelId | null) => void;
  selection: Selection;
  select: (selection: Selection) => void;
  view: ViewMode;
  openVersion: (versionId: string) => void;
  backToDraft: () => void;
  /** Ids changed recently (by the agent or an op); timeline and panels highlight them briefly. */
  flashed: ReadonlySet<string>;
  flash: (ids: string[]) => void;
  toasts: Toast[];
  notify: (text: string, tone?: Toast["tone"]) => void;
  dismissToast: (id: number) => void;
  /** Mentions queued by "Ask about this" for the chat composer. */
  pendingMentions: Mention[];
  askAbout: (mention: Mention) => void;
  /** The chat composer took the queued mentions. */
  clearMentions: () => void;
  /**
   * Follow a `ui_focus` from the agent: open the draft, move the playhead and select. Does nothing and
   * returns false while the user is playing, so the agent never yanks the playhead mid-watch.
   */
  focus: (target: FocusTarget) => boolean;
  playhead: Playhead;
};

const EditorContext = createContext<EditorContextValue | null>(null);

const FLASH_MS = 2400;
const TOAST_MS = 4200;

export function EditorProvider({ videoId, children }: { videoId: string; children: ReactNode }) {
  const [panel, setPanel] = useState<PanelId | null>("script");
  const [selection, select] = useState<Selection>(null);
  const [view, setView] = useState<ViewMode>({ kind: "draft" });
  const [flashed, setFlashed] = useState<ReadonlySet<string>>(new Set());
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [pendingMentions, setPendingMentions] = useState<Mention[]>([]);
  const [playhead] = useState(() => new Playhead());
  const toastId = useRef(0);

  const flash = useCallback((ids: string[]) => {
    if (!ids.length) return;
    setFlashed((prev) => new Set([...prev, ...ids]));
    setTimeout(() => {
      setFlashed((prev) => {
        const next = new Set(prev);
        ids.forEach((id) => next.delete(id));
        return next;
      });
    }, FLASH_MS);
  }, []);

  const dismissToast = useCallback(
    (id: number) => setToasts((all) => all.filter((t) => t.id !== id)),
    [],
  );

  const notify = useCallback(
    (text: string, tone: Toast["tone"] = "info") => {
      const id = ++toastId.current;
      setToasts((all) => [...all.slice(-2), { id, text, tone }]);
      setTimeout(() => dismissToast(id), TOAST_MS);
    },
    [dismissToast],
  );

  const openVersion = useCallback(
    (versionId: string) => {
      setView({ kind: "version", versionId });
      select(null);
      playhead.seek(0);
      playhead.setPlaying(false);
    },
    [playhead],
  );

  const backToDraft = useCallback(() => {
    setView({ kind: "draft" });
    select(null);
    playhead.setPlaying(false);
  }, [playhead]);

  const askAbout = useCallback((mention: Mention) => {
    setPendingMentions((all) => [
      ...all.filter((m) => JSON.stringify(m) !== JSON.stringify(mention)),
      mention,
    ]);
  }, []);

  const clearMentions = useCallback(() => setPendingMentions([]), []);

  const focus = useCallback(
    (target: FocusTarget): boolean => {
      if (playhead.get().playing) return false;
      setView({ kind: "draft" });
      playhead.seek(target.out_t);
      const first = target.selection?.ids[0];
      if (target.selection && first) select({ kind: target.selection.kind, id: first });
      return true;
    },
    [playhead],
  );

  const value = useMemo<EditorContextValue>(
    () => ({
      videoId,
      panel,
      setPanel,
      selection,
      select,
      view,
      openVersion,
      backToDraft,
      flashed,
      flash,
      toasts,
      notify,
      dismissToast,
      pendingMentions,
      askAbout,
      clearMentions,
      focus,
      playhead,
    }),
    [
      videoId,
      panel,
      selection,
      view,
      openVersion,
      backToDraft,
      flashed,
      flash,
      toasts,
      notify,
      dismissToast,
      pendingMentions,
      askAbout,
      clearMentions,
      focus,
      playhead,
    ],
  );
  return <EditorContext.Provider value={value}>{children}</EditorContext.Provider>;
}

export function useEditor(): EditorContextValue {
  const ctx = useContext(EditorContext);
  if (!ctx) throw new Error("useEditor needs an <EditorProvider>");
  return ctx;
}

/** Re-renders on every playhead move; use only where the time is shown. */
export function usePlayhead() {
  const { playhead } = useEditor();
  return { ...usePlayheadState(playhead), playhead };
}
