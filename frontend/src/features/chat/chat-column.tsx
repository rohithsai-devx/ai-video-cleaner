"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { $api, fetchClient } from "@/api/client";
import { streamChat } from "@/api/sse";
import type { ChatEvent, ChatView, Mention, UiFocusData } from "@/api/types";
import { cx } from "@/ui/cx";
import {
  deriveView,
  emptyLog,
  ingest,
  phaseText,
  type ChatLog,
  type EventSource,
  type SentView,
} from "./chat-log";
import { describeChatView } from "./describe-op";
import { ChatComposer, type ComposerMention } from "./chat-composer";
import { ChatMessages } from "./chat-messages";

// The props are the contract with app/ (see the editor route).
export type ChatColumnProps = {
  videoId: string;
  /** Mentions queued by the editor ("Ask about this"); shown as chips in the composer. */
  pendingMentions: Mention[];
  /** The composer took (or the user removed) the queued mentions. */
  onMentionsTaken: () => void;
  /** Human label for a mention chip, e.g. "Clip 3 · Members page" or "0:41–0:45". */
  describeMention: (mention: Mention) => string;
  /** Items the user can @-mention (clips, lines, zooms, titles, blurs of the draft), with labels. */
  mentionOptions: () => { mention: Mention; label: string }[];
  /** The user clicked a mention chip in the transcript: select it in the editor. */
  onMentionClick: (mention: Mention) => void;
  /** A draft_change event arrived: refresh the draft and highlight `changed`. */
  onDraftChange: (changed: string[], revAfter: number) => void;
  /** The editor view at send time (playhead, selection, panel); sent as the message's `view`. */
  getView?: () => ChatView | null;
  /**
   * The agent pointed at something (a live ui_focus event, or "Show me"): move the editor there.
   * Returns whether it moved (false while the video plays). Not called for replayed events.
   */
  onUiFocus?: (data: UiFocusData) => boolean;
  /** Context chip text for a user message's view; defaults to "at 0:12 · Clip 3 selected". */
  describeView?: (view: ChatView) => string;
};

/** After a reconnect, saved events replayed before this long (or the first live-only event) are history. */
const CATCH_UP_MS = 1000;

type Body = { text: string; mentions: Mention[]; view?: ChatView; steer: boolean };

/** The saved shape of a sent view (every optional field present). */
const toSent = (v: ChatView): SentView => ({
  playhead_out_t: v.playhead_out_t,
  selection: v.selection ?? null,
  panel: v.panel ?? null,
});

const errorMessage = (error: unknown, fallback: string) =>
  error && typeof error === "object" && "message" in error && typeof error.message === "string"
    ? error.message
    : fallback;

const sameMention = (a: Mention, b: Mention) =>
  a.kind === b.kind &&
  ("id" in a && "id" in b
    ? a.id === b.id
    : "src" in a && "src" in b && a.src[0] === b.src[0] && a.src[1] === b.src[1]);

function uniqueMentions(list: Mention[]): Mention[] {
  return list.filter((m, i) => list.findIndex((o) => sameMention(o, m)) === i);
}

type Notice = { kind: "turn_running" } | { kind: "error"; message: string };

/** The editor's chat column (design §10, §11, §14): one chat per video, one turn at a time. */
export function ChatColumn({
  videoId,
  pendingMentions,
  onMentionsTaken,
  describeMention,
  mentionOptions,
  onMentionClick,
  onDraftChange,
  getView,
  onUiFocus,
  describeView,
}: ChatColumnProps) {
  const qc = useQueryClient();
  const chats = $api.useQuery("get", "/videos/{video_id}/chats", {
    params: { path: { video_id: videoId } },
  });
  const [createdId, setCreatedId] = useState<string | null>(null);
  const chatId = chats.data?.[0]?.chat_id ?? createdId;

  const history = $api.useQuery(
    "get",
    "/chats/{chat_id}/events",
    { params: { path: { chat_id: chatId ?? "" }, query: { after: 0 } } },
    { enabled: chatId !== null, staleTime: Infinity },
  );

  const [log, setLog] = useState<ChatLog>(emptyLog);
  const logRef = useRef(log);
  const add = useCallback((events: readonly ChatEvent[], source: EventSource) => {
    const r = ingest(logRef.current, events, source);
    logRef.current = r.log;
    if (r.added.length) setLog(r.log);
    return r.added;
  }, []);

  const onDraftChangeRef = useRef(onDraftChange);
  const onUiFocusRef = useRef(onUiFocus);
  useEffect(() => {
    onDraftChangeRef.current = onDraftChange;
    onUiFocusRef.current = onUiFocus;
  }, [onDraftChange, onUiFocus]);

  // ui_focus lines whose last attempt did not move the editor (keyed like the chat items).
  const [focusBlocked, setFocusBlocked] = useState<ReadonlySet<string>>(() => new Set());
  const focus = useCallback((key: string | null, data: UiFocusData) => {
    const follow = onUiFocusRef.current;
    if (!follow) return;
    const moved = follow(data);
    if (key === null) return;
    setFocusBlocked((prev) => {
      if (prev.has(key) === !moved) return prev;
      const next = new Set(prev);
      if (moved) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  // Saved history first, then the stream from the last saved seq.
  const historyReady = chatId !== null && history.isSuccess;
  useEffect(() => {
    if (!history.data) return;
    // SAFETY: openapi-fetch widens tuples (a range mention's src) to number[]; the JSON is ChatEvent.
    add(history.data as ChatEvent[], "history");
  }, [history.data, add]);

  const [streamState, setStreamState] = useState<"open" | "reconnecting" | "closed">("closed");
  useEffect(() => {
    if (!historyReady || chatId === null) return;
    const last = logRef.current.lastSeq;
    // After a reconnect the server first replays the saved events we missed: those are history for
    // ui_focus (the editor does not jump to where the agent pointed while we were away).
    let dropped = false;
    let catchUpUntil = 0;
    const close = streamChat(
      chatId,
      {
        onEvent: (event) => {
          if (event.seq === null) catchUpUntil = 0;
          const replay = event.seq !== null && Date.now() < catchUpUntil;
          for (const e of add([event], "stream")) {
            if (e.type === "draft_change")
              onDraftChangeRef.current(e.data.changed, e.data.rev_after);
            else if (e.type === "ui_focus" && !replay)
              focus(e.seq === null ? null : `s${e.seq}`, e.data);
          }
        },
        onState: (state) => {
          if (state === "reconnecting") dropped = true;
          else if (state === "open" && dropped) catchUpUntil = Date.now() + CATCH_UP_MS;
          setStreamState(state);
        },
      },
      { lastEventId: last ? String(last) : null },
    );
    return close;
  }, [historyReady, chatId, add, focus]);

  const view = useMemo(() => deriveView(log), [log]);
  const running = view.runningTurnId !== null;

  /* ------------------------------ composer ------------------------------ */

  const [text, setText] = useState("");
  const [extra, setExtra] = useState<Mention[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [stoppingTurn, setStoppingTurn] = useState<string | null>(null);
  const stopping = running && stoppingTurn === view.runningTurnId;

  const attached = uniqueMentions([...pendingMentions, ...extra]);
  const composerMentions: ComposerMention[] = attached.map((m) => ({
    mention: m,
    label: describeMention(m),
    onRemove: () => {
      const rest = attached.filter((o) => !sameMention(o, m));
      setExtra(rest);
      if (pendingMentions.length) onMentionsTaken();
    },
  }));

  const post = async (body: Body) => {
    setBusy(true);
    setNotice(null);
    try {
      let cid = chatId;
      if (cid === null) {
        const created = await fetchClient.POST("/videos/{video_id}/chats", {
          params: { path: { video_id: videoId } },
        });
        if (!created.data) throw new Error(errorMessage(created.error, "Could not start a chat."));
        cid = created.data.chat_id;
        setCreatedId(cid);
        void qc.invalidateQueries({
          queryKey: [
            "get",
            "/videos/{video_id}/chats",
            { params: { path: { video_id: videoId } } },
          ],
        });
      }
      const r = await fetchClient.POST("/chats/{chat_id}/messages", {
        params: { path: { chat_id: cid } },
        body,
      });
      if (r.error?.code === "turn_running") {
        setNotice({ kind: "turn_running" });
        return false;
      }
      if (!r.data) throw new Error(errorMessage(r.error, "Could not send the message."));
      add(
        [
          {
            type: "user",
            seq: r.data.seq,
            turn_id: r.data.turn_id,
            chat_id: cid,
            at: new Date().toISOString(),
            data: {
              text: body.text,
              mentions: body.mentions,
              view: body.view ? toSent(body.view) : null,
              steer: body.steer,
            },
          },
        ],
        "local",
      );
      return true;
    } catch (e) {
      setNotice({
        kind: "error",
        message: e instanceof Error ? e.message : "Could not send the message.",
      });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const sendComposer = async (steer: boolean) => {
    const t = text.trim();
    if (!t) return;
    const v = getView?.() ?? null;
    const body: Body = { text: t, mentions: attached, ...(v ? { view: v } : {}), steer };
    if (await post(body)) {
      setText("");
      setExtra([]);
      if (pendingMentions.length) onMentionsTaken();
    }
  };

  const stop = async () => {
    const tid = view.runningTurnId;
    if (!tid) return;
    setStoppingTurn(tid);
    const r = await fetchClient.POST("/turns/{turn_id}/stop", {
      params: { path: { turn_id: tid } },
    });
    if (!r.response.ok) {
      setStoppingTurn(null);
      setNotice({ kind: "error", message: errorMessage(r.error, "Could not stop the agent.") });
    }
  };

  const retry =
    !running && !busy && view.lastUser
      ? () => {
          const u = view.lastUser;
          if (u)
            void post({
              text: u.text,
              mentions: u.mentions,
              ...(u.view ? { view: u.view } : {}),
              steer: false,
            });
        }
      : null;

  /* ------------------------------ scrolling ------------------------------ */

  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [view]);

  /* -------------------------------- render -------------------------------- */

  const loadFailed = chats.isError || history.isError;
  const loading = chats.isPending || (chatId !== null && history.isPending);
  const status = phaseText(view.phase, view.runningLabel, stopping);
  const dotActive = view.active;

  return (
    <div className="flex h-full min-h-0 flex-col bg-ed-chrome text-[13px] text-ed-text">
      <header className="flex h-11 shrink-0 items-center gap-2 border-b border-ed-line px-3.5">
        <span
          aria-hidden="true"
          className={cx(
            "size-2 shrink-0 rounded-full",
            dotActive
              ? "animate-pulse bg-ed-accent"
              : view.phase === "error"
                ? "bg-ed-danger"
                : view.phase === "stopped"
                  ? "bg-ed-warn"
                  : "bg-ed-ok",
          )}
        />
        <h2 className="font-semibold">Editor agent</h2>
        <span role="status" className="min-w-0 truncate text-[12px] text-ed-muted">
          · {status}
        </span>
        {streamState === "reconnecting" ? (
          <span className="ml-auto shrink-0 text-[11px] text-ed-dim">Reconnecting…</span>
        ) : null}
      </header>

      <div
        ref={scroller}
        role="log"
        aria-live="polite"
        aria-label="Conversation with the editor agent"
        aria-busy={loading}
        onScroll={(e) => {
          const el = e.currentTarget;
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        }}
        className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3.5"
      >
        {loadFailed ? (
          <div role="alert" className="text-[12.5px] text-ed-muted">
            <p>Could not load the chat.</p>
            <button
              type="button"
              onClick={() => void (chats.isError ? chats.refetch() : history.refetch())}
              className="mt-1.5 rounded-[7px] border border-ed-line2 px-2.5 py-1 text-[12px] hover:bg-ed-hover"
            >
              Try again
            </button>
          </div>
        ) : !loading && view.items.length === 0 ? (
          <p className="text-[12.5px] leading-relaxed text-ed-muted">
            Tell the editor agent what to change: cut a part, rewrite a line, change the voice. Use
            @ to point at a clip, line, zoom, title or blur box.
          </p>
        ) : (
          <ChatMessages
            items={view.items}
            describeMention={describeMention}
            onMentionClick={onMentionClick}
            onRetry={retry}
            describeView={(v) =>
              describeView ? describeView(v) : describeChatView(v, describeMention)
            }
            onShowFocus={onUiFocus ? focus : null}
            focusBlocked={focusBlocked}
          />
        )}
      </div>

      {notice ? (
        <div
          role="alert"
          className="mx-3 mb-2 flex items-center gap-2 rounded-[10px] border border-ed-line2 bg-ed-raised px-3 py-2 text-[12px] text-ed-muted"
        >
          <span className="min-w-0 flex-1">
            {notice.kind === "turn_running"
              ? "The agent is still working on a turn."
              : notice.message}
          </span>
          {notice.kind === "turn_running" ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => void sendComposer(true)}
              className="shrink-0 rounded-[7px] border border-ed-line2 px-2 py-0.5 text-ed-text hover:bg-ed-hover"
            >
              Send as steer
            </button>
          ) : null}
          <button
            type="button"
            aria-label="Dismiss"
            onClick={() => setNotice(null)}
            className="shrink-0 px-1 text-ed-dim hover:text-ed-text"
          >
            ×
          </button>
        </div>
      ) : null}

      <ChatComposer
        text={text}
        onTextChange={setText}
        mentions={composerMentions}
        mentionOptions={mentionOptions}
        onAddMention={(m) => setExtra((xs) => uniqueMentions([...xs, m]))}
        running={running}
        stopping={stopping}
        busy={busy}
        disabled={loading || loadFailed}
        onSend={() => void sendComposer(running)}
        onStop={() => void stop()}
      />
    </div>
  );
}
