"use client";

import {
  ArrowClockwise,
  ArrowCounterClockwise,
  ChatCircle,
  ClosedCaptioning,
  FilmStrip,
  MagicWand,
  Microphone,
  SidebarSimple,
  TextAlignLeft,
  X,
  type Icon,
} from "@phosphor-icons/react";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { $api, fetchClient } from "@/api/client";
import { streamVideo } from "@/api/sse";
import { ThemeToggle } from "@/ui/theme-toggle";
import { Wordmark } from "@/ui/wordmark";
import { cx } from "@/ui/cx";
import { IssuesButton } from "./issues/issues-button";
import { ConflictBanner, IssuesIntroducedToast } from "./issues/notices";
import { IconButton } from "./chrome";
import { CaptionsPanel } from "./panels/captions-panel";
import { MediaPanel } from "./panels/media-panel";
import { ScriptPanel } from "./panels/script-panel";
import { StylePanel } from "./panels/style-panel";
import { VoicePanel } from "./panels/voice-panel";
import { Preview } from "./preview/preview";
import { Transport } from "./preview/transport";
import { ExportButton } from "./publish/export-button";
import { ShareButton } from "./publish/share-button";
import { EditorProvider, useEditor, type PanelId } from "./state/editor-store";
import { draftKey, useDraft, useEditorDoc, useHistory } from "./state/use-draft";
import { reconcileVideoStream } from "./video-stream-sync";
import { Timeline } from "./timeline/timeline";
import { SaveVersionButton } from "./versions/save-version-button";
import { VersionBanner } from "./versions/version-banner";
import { VersionsMenu } from "./versions/versions-menu";

const PANELS: { id: PanelId; label: string; icon: Icon; body: () => ReactNode }[] = [
  { id: "script", label: "Script", icon: TextAlignLeft, body: () => <ScriptPanel /> },
  { id: "media", label: "Media", icon: FilmStrip, body: () => <MediaPanel /> },
  { id: "voice", label: "Voice", icon: Microphone, body: () => <VoicePanel /> },
  { id: "captions", label: "Captions", icon: ClosedCaptioning, body: () => <CaptionsPanel /> },
  { id: "style", label: "Style", icon: MagicWand, body: () => <StylePanel /> },
];

/**
 * The editor (design §1, D1): icon rail + left panel, preview over timeline, chat on the right.
 * `chat` renders inside the editor context, so app/ can wire the chat feature to editor state.
 */
export function EditorScreen({ videoId, chat }: { videoId: string; chat: () => ReactNode }) {
  return (
    <EditorProvider videoId={videoId}>
      <EditorLayout chat={chat} />
    </EditorProvider>
  );
}

function EditorLayout({ chat }: { chat: () => ReactNode }) {
  const { panel, setPanel } = useEditor();
  const [mobileChat, setMobileChat] = useState(false);
  const active = PANELS.find((p) => p.id === panel) ?? null;
  useVideoEvents();
  useShortcuts();

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-ed-page text-[13px] leading-[1.45] text-ed-text antialiased">
      <TopBar />
      <button
        type="button"
        aria-expanded={mobileChat}
        onClick={() => setMobileChat((open) => !open)}
        className="flex shrink-0 items-center justify-end gap-2 border-b border-ed-line bg-ed-chrome px-3 py-2 text-ed-text xl:hidden"
      >
        <ChatCircle size={16} aria-hidden="true" /> {mobileChat ? "Hide chat" : "Show chat"}
      </button>
      <div className="relative flex min-h-0 flex-1">
        <nav
          aria-label="Editor panels"
          className="z-10 flex w-14 shrink-0 sm:w-[68px] flex-col gap-1 border-r border-ed-line bg-ed-chrome py-2"
        >
          {PANELS.map(({ id, label, icon: PanelIcon }) => (
            <button
              key={id}
              type="button"
              aria-pressed={panel === id}
              onClick={() => setPanel(panel === id ? null : id)}
              className={cx(
                "mx-1.5 flex flex-col items-center gap-1 rounded-lg py-2 text-[11px] transition-colors",
                panel === id
                  ? "bg-ed-raised text-ed-text"
                  : "text-ed-muted hover:bg-ed-hover hover:text-ed-text",
              )}
            >
              <PanelIcon size={20} weight={panel === id ? "fill" : "regular"} aria-hidden="true" />
              {label}
            </button>
          ))}
        </nav>
        {active ? (
          <aside
            aria-label={active.label}
            className="absolute inset-y-0 left-14 z-10 flex w-[min(300px,calc(100%-56px))] shrink-0 flex-col border-r border-ed-line bg-ed-panel shadow-xl sm:left-[68px] lg:static lg:w-[300px] lg:shadow-none"
          >
            <div className="flex h-11 items-center justify-between border-b border-ed-line px-3.5 font-semibold">
              <h2 className="m-0 font-sans text-[13px] font-semibold tracking-normal">
                {active.label}
              </h2>
              <IconButton label="Close panel" onClick={() => setPanel(null)}>
                <SidebarSimple size={16} aria-hidden="true" />
              </IconButton>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-3.5">{active.body()}</div>
          </aside>
        ) : null}
        <main className="flex min-w-0 flex-1 flex-col">
          <VersionBanner />
          <ConflictBanner />
          <div className="flex min-h-0 flex-1 flex-col">
            <Preview />
          </div>
          <Transport />
          <Timeline />
        </main>
        <aside
          aria-label="Chat"
          className={cx(
            "absolute inset-y-0 right-0 z-20 w-[min(100%,340px)] shrink-0 flex-col border-l border-ed-line bg-ed-panel xl:static xl:flex",
            mobileChat ? "flex" : "hidden",
          )}
        >
          {chat()}
        </aside>
      </div>
      <Toasts />
      <IssuesIntroducedToast />
    </div>
  );
}

function TopBar() {
  const { videoId, view } = useEditor();
  const draft = useDraft();
  const history = useHistory();
  const editable = view.kind === "draft";
  const d = draft.data;

  return (
    <header className="relative flex min-h-12 shrink-0 flex-wrap items-center gap-2.5 border-b border-ed-line bg-ed-chrome px-3 py-1 pr-14 xl:pr-3">
      <Link
        href="/library"
        className="flex items-center gap-2 font-bold tracking-tight text-ed-text no-underline"
      >
        <Wordmark />
      </Link>
      <span className="text-ed-dim">/</span>
      <TitleInput videoId={videoId} />
      <VersionsMenu />
      {editable && d?.dirty ? (
        <span className="flex items-center gap-1.5 text-xs text-ed-warn">
          <span className="size-[7px] rounded-full bg-ed-warn" aria-hidden="true" />
          Unsaved changes
        </span>
      ) : null}
      <span className="flex-1" />
      <IconButton
        label="Undo (⌘Z)"
        disabled={!editable || !d?.can_undo || history.pending}
        onClick={history.undo}
      >
        <ArrowCounterClockwise size={16} aria-hidden="true" />
      </IconButton>
      <IconButton
        label="Redo (⇧⌘Z)"
        disabled={!editable || !d?.can_redo || history.pending}
        onClick={history.redo}
      >
        <ArrowClockwise size={16} aria-hidden="true" />
      </IconButton>
      <IssuesButton />
      <SaveVersionButton />
      <ShareButton />
      <ExportButton />
      <ThemeToggle className="absolute right-3 top-1.5 xl:static" />
    </header>
  );
}

function TitleInput({ videoId }: { videoId: string }) {
  const qc = useQueryClient();
  const { notify } = useEditor();
  const video = $api.useQuery("get", "/videos/{video_id}", {
    params: { path: { video_id: videoId } },
  });
  const saved = video.data?.title ?? "";
  const [value, setValue] = useState<string | null>(null);
  const shown = value ?? saved;

  async function commit() {
    const title = (value ?? "").trim();
    setValue(null);
    if (!title || title === saved) return;
    const res = await fetchClient.PATCH("/videos/{video_id}", {
      params: { path: { video_id: videoId } },
      body: { title },
    });
    if (res.data) {
      await qc.invalidateQueries({ queryKey: ["get", "/videos/{video_id}"] });
    } else {
      notify("Could not rename the video.", "error");
    }
  }

  return (
    <input
      aria-label="Video title"
      value={shown}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => void commit()}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") {
          setValue(null);
          e.currentTarget.blur();
        }
      }}
      maxLength={200}
      className="w-36 min-w-0 rounded-md sm:w-[220px] border border-transparent bg-transparent px-1.5 py-1 font-medium text-ed-text outline-none hover:border-ed-line2 focus:border-ed-accent focus:bg-ed-panel"
    />
  );
}

function Toasts() {
  const { toasts, dismissToast } = useEditor();
  if (!toasts.length) return null;
  return (
    <div
      className="pointer-events-none fixed bottom-6 left-1/2 z-50 flex -translate-x-1/2 flex-col items-center gap-2"
      aria-live="polite"
    >
      {toasts.map((t) => (
        <div
          key={t.id}
          role={t.tone === "error" ? "alert" : "status"}
          className={cx(
            "pointer-events-auto flex items-center gap-2 rounded-lg border px-3.5 py-2 text-[12.5px] shadow-lg",
            t.tone === "error"
              ? "border-ed-danger/40 bg-ed-raised text-ed-text"
              : "border-ed-line2 bg-ed-raised text-ed-text",
          )}
        >
          {t.tone === "error" ? (
            <span className="size-2 rounded-full bg-ed-danger" aria-hidden="true" />
          ) : null}
          {t.tone === "success" ? (
            <span className="size-2 rounded-full bg-ed-ok" aria-hidden="true" />
          ) : null}
          {t.text}
          <button
            type="button"
            aria-label="Dismiss"
            onClick={() => dismissToast(t.id)}
            className="text-ed-dim hover:text-ed-text"
          >
            <X size={12} aria-hidden="true" />
          </button>
        </div>
      ))}
    </div>
  );
}

/** Non-chat updates for this video (design §10): keep the draft, audio and renders fresh. */
function useVideoEvents() {
  const { videoId } = useEditor();
  const qc = useQueryClient();
  useEffect(() => {
    return streamVideo(videoId, {
      onState: (state) => {
        if (state === "open") reconcileVideoStream(qc, videoId);
      },
      onEvent: (event) => {
        switch (event.type) {
          case "draft.changed":
          case "audio.ready":
            void qc.invalidateQueries({ queryKey: draftKey(videoId) });
            break;
          case "video.status":
            void qc.invalidateQueries({ queryKey: ["get", "/videos/{video_id}"] });
            break;
          case "job.updated":
            if (event.data.kind === "render")
              void qc.invalidateQueries({ queryKey: ["get", "/renders/{render_id}"] });
            break;
        }
      },
    });
  }, [qc, videoId]);
}

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

/** Space plays/pauses, ⌘Z / ⇧⌘Z undo and redo the draft, Escape clears the selection. */
function useShortcuts() {
  const { playhead, select, view } = useEditor();
  const history = useHistory();
  const doc = useEditorDoc();
  const canUndo = view.kind === "draft" && Boolean(doc.data?.draft?.can_undo);
  const canRedo = view.kind === "draft" && Boolean(doc.data?.draft?.can_redo);
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (isTyping(e.target)) return;
      const mod = e.metaKey || e.ctrlKey;
      if (e.key === " " && !mod) {
        e.preventDefault();
        playhead.toggle();
      } else if (mod && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) {
          if (canRedo) history.redo();
        } else if (canUndo) history.undo();
      } else if (e.key === "Escape") {
        select(null);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [playhead, select, history, canUndo, canRedo]);
}
