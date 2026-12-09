"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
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
import { ChatMessages, WorkingRow } from "./chat-messages";
import { useMessageScroller } from "./message-scroller";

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

/** `here`: the running turn belongs to this chat, so the message can join it as a steer. */
type Notice = { kind: "turn_running"; here: boolean } | { kind: "error"; message: string };

const NEW_COMMAND = "/new";

/**
 * The editor's chat column (design §10, §11, §14). A video can hold several chats; the newest opens,
 * older ones stay readable, and "New chat" or `/new` starts another. One turn runs per video.
 */
export function ChatColumn(props: ChatColumnProps) {
  const { videoId } = props;
  const qc = useQueryClient();
  const chats = $api.useQuery("get", "/videos/{video_id}/chats", {
    params: { path: { video_id: videoId } },
  });
  // The chat the reader picked or started; null follows the newest (or the one the first send creates).
  const [selected, setSelected] = useState<string | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [newChatError, setNewChatError] = useState<string | null>(null);
  const list = chats.data ?? [];
  const chatId = selected ?? list.at(-1)?.chat_id ?? createdId;

  const refreshList = () =>
    qc.invalidateQueries({
      queryKey: ["get", "/videos/{video_id}/chats", { params: { path: { video_id: videoId } } }],
    });

  const newChat = async () => {
    setCreating(true);
    setNewChatError(null);
    try {
      const created = await fetchClient.POST("/videos/{video_id}/chats", {
        params: { path: { video_id: videoId } },
      });
      if (!created.data) throw new Error(errorMessage(created.error, "Could not start a chat."));
      setSelected(created.data.chat_id);
      await refreshList();
      return true;
    } catch (e) {
      setNewChatError(e instanceof Error ? e.message : "Could not start a chat.");
      return false;
    } finally {
      setCreating(false);
    }
  };

  const sessions =
    list.length > 1 ? (
      <label className="flex min-w-0 items-center">
        <span className="sr-only">Chat session</span>
        <select
          value={chatId ?? ""}
          onChange={(e) => setSelected(e.target.value)}
          className="max-w-36 truncate rounded-[7px] border border-ed-line2 bg-ed-chrome px-1.5 py-0.5 text-[12px] text-ed-text"
        >
          {list.map((c, i) => (
            <option key={c.chat_id} value={c.chat_id}>
              {`Chat ${i + 1} · ${new Date(c.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}`}
            </option>
          ))}
        </select>
      </label>
    ) : null;

  return (
    <ChatThread
      // A picked or new chat is a fresh transcript; the first send creating a chat is not.
      key={selected ?? "newest"}
      {...props}
      chatId={chatId}
      listLoading={chats.isPending}
      listFailed={chats.isError}
      onReloadList={() => void chats.refetch()}
      onChatCreated={(id) => {
        setCreatedId(id);
        void refreshList();
      }}
      onNewChat={newChat}
      creatingChat={creating}
      newChatError={newChatError}
      sessions={sessions}
    />
  );
}

type ThreadProps = ChatColumnProps & {
  chatId: string | null;
  listLoading: boolean;
  listFailed: boolean;
  onReloadList: () => void;
  onChatCreated: (chatId: string) => void;
  onNewChat: () => Promise<boolean>;
  creatingChat: boolean;
  newChatError: string | null;
  sessions: ReactNode;
};

function ChatThread({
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
  chatId,
  listLoading,
  listFailed,
  onReloadList,
  onChatCreated,
  onNewChat,
  creatingChat,
  newChatError,
  sessions,
}: ThreadProps) {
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
        onChatCreated(cid);
      }
      const r = await fetchClient.POST("/chats/{chat_id}/messages", {
        params: { path: { chat_id: cid } },
        body,
      });
      if (r.error?.code === "turn_running") {
        setNotice({
          kind: "turn_running",
          here: !("chat_id" in r.error) || (r.error.chat_id ?? cid) === cid,
        });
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
    if (t === NEW_COMMAND) {
      if (running) {
        setNotice({
          kind: "error",
          message: "Stop the agent or wait for it before starting a new chat.",
        });
        return;
      }
      if (await onNewChat()) setText("");
      return;
    }
    const v = getView?.() ?? null;
    const body: Body = { text: t, mentions: attached, ...(v ? { view: v } : {}), steer };
    if (!steer) anchorNextMessage();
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

  const lastUserKey = useMemo(
    () => view.items.findLast((item) => item.kind === "user")?.key ?? null,
    [view.items],
  );
  const { viewportRef, spacerRef, away, anchorNextMessage, jumpToLatest } = useMessageScroller(
    lastUserKey,
    view.items.length,
  );

  /* -------------------------------- render -------------------------------- */

  const loadFailed = listFailed || history.isError;
  const loading = listLoading || (chatId !== null && history.isPending);
  const shownNotice: Notice | null =
    notice ?? (newChatError ? { kind: "error", message: newChatError } : null);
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
          <span className="shrink-0 text-[11px] text-ed-dim">Reconnecting…</span>
        ) : null}
        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          {sessions}
          <button
            type="button"
            disabled={running || creatingChat || loading}
            title={running ? "Wait for the agent or stop it first" : undefined}
            onClick={() => void onNewChat()}
            className="rounded-[7px] border border-ed-line2 px-2 py-0.5 text-[12px] hover:bg-ed-hover disabled:opacity-50"
          >
            New chat
          </button>
        </div>
      </header>

      <div className="relative flex min-h-0 flex-1 flex-col">
        <div
          ref={viewportRef}
          role="log"
          tabIndex={0}
          aria-live="polite"
          aria-label="Conversation with the editor agent"
          // Busy while loading or streaming: the log is read once the turn settles, not token by token.
          aria-busy={loading || running}
          className="relative min-h-0 flex-1 overflow-y-auto [overflow-anchor:none] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ed-accent"
        >
          <div className="flex flex-col gap-3 p-3.5">
            {loadFailed ? (
              <div role="alert" className="text-[12.5px] text-ed-muted">
                <p>Could not load the chat.</p>
                <button
                  type="button"
                  onClick={() => void (listFailed ? onReloadList() : history.refetch())}
                  className="mt-1.5 rounded-[7px] border border-ed-line2 px-2.5 py-1 text-[12px] hover:bg-ed-hover"
                >
                  Try again
                </button>
              </div>
            ) : !loading && view.items.length === 0 ? (
              <p className="text-[12.5px] leading-relaxed text-ed-muted">
                Tell the editor agent what to change: cut a part, rewrite a line, change the voice.
                Use @ to point at a clip, line, zoom, title or blur box. Type /new to start another
                chat.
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
            {running ? <WorkingRow label={status} /> : null}
            <div ref={spacerRef} aria-hidden="true" className="-mt-3 shrink-0" />
          </div>
        </div>
        {away ? (
          <button
            type="button"
            onClick={jumpToLatest}
            className="absolute bottom-2 left-1/2 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-ed-line2 bg-ed-raised px-3 py-1 text-[12px] text-ed-text shadow-md hover:bg-ed-hover"
          >
            {running ? "Responding… · Jump to latest" : "Jump to latest"}
          </button>
        ) : null}
      </div>

      {shownNotice ? (
        <div
          role="alert"
          className="mx-3 mb-2 flex items-center gap-2 rounded-[10px] border border-ed-line2 bg-ed-raised px-3 py-2 text-[12px] text-ed-muted"
        >
          <span className="min-w-0 flex-1">
            {shownNotice.kind === "turn_running"
              ? shownNotice.here
                ? "The agent is still working on a turn."
                : "The agent is working in another chat on this video."
              : shownNotice.message}
          </span>
          {shownNotice.kind === "turn_running" && shownNotice.here ? (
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
