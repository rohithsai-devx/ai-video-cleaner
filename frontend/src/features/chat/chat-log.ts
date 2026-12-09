/**
 * The chat's event log and the view derived from it (design §10, §11, §14). Pure: the column feeds
 * saved events (history), streamed events (saved + live) and its own accepted messages in here, and
 * renders what `deriveView` returns.
 */
import type { ChatEvent, ChatPhase, Mention, OpOut, UiFocusData } from "@/api/types";

/** The editor view a user message carried (playhead, selection, panel), as saved. */
export type SentView = NonNullable<Extract<ChatEvent, { type: "user" }>["data"]["view"]>;

/** Where an event came from: the saved history, the SSE stream, or this client's accepted POST. */
export type EventSource = "history" | "stream" | "local";

type Logged = { key: string; event: ChatEvent; source: EventSource };

export type ChatLog = {
  readonly entries: readonly Logged[];
  readonly seqs: ReadonlySet<number>;
  /** Highest saved seq seen (0 when none): resume the stream after it. */
  readonly lastSeq: number;
  readonly nextLocal: number;
};

export const emptyLog: ChatLog = { entries: [], seqs: new Set(), lastSeq: 0, nextLocal: 0 };

/**
 * Adds events to the log. Saved events (seq set) are kept once each, in seq order among saved
 * events; live events (seq null) are appended as they arrive. Returns the events that were new.
 */
export function ingest(
  log: ChatLog,
  incoming: readonly ChatEvent[],
  source: EventSource,
): { log: ChatLog; added: ChatEvent[] } {
  const ordered =
    source === "history" ? [...incoming].sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0)) : incoming;
  const entries = [...log.entries];
  const seqs = new Set(log.seqs);
  let { lastSeq, nextLocal } = log;
  const added: ChatEvent[] = [];
  for (const event of ordered) {
    if (event.seq !== null) {
      if (seqs.has(event.seq)) continue;
      seqs.add(event.seq);
      const entry = { key: `s${event.seq}`, event, source };
      if (event.seq > lastSeq) {
        entries.push(entry);
        lastSeq = event.seq;
      } else {
        // An older saved event arriving late: place it after the last saved event before it.
        let at = 0;
        for (let i = entries.length - 1; i >= 0; i--) {
          const s = entries[i].event.seq;
          if (s !== null && s < event.seq) {
            at = i + 1;
            break;
          }
        }
        entries.splice(at, 0, entry);
      }
    } else {
      entries.push({ key: `l${nextLocal++}`, event, source });
    }
    added.push(event);
  }
  if (!added.length) return { log, added };
  return { log: { entries, seqs, lastSeq, nextLocal }, added };
}

/* ---------------------------------- view ---------------------------------- */

export type ToolStep = {
  kind: "tool";
  key: string;
  callId: string;
  tool: string;
  label: string;
  status: "running" | "ok" | "failed" | "cancelled";
  summary: string | null;
  frames: string[];
};

export type SubagentStep = {
  kind: "subagent";
  key: string;
  name: string;
  question: string;
  answer: string | null;
  status: "running" | "done" | "failed" | "cancelled";
};

export type Step = ToolStep | SubagentStep;

export type ChatItem =
  | {
      kind: "user";
      key: string;
      turnId: string | null;
      text: string;
      mentions: Mention[];
      view: SentView | null;
      steer: boolean;
    }
  | { kind: "thinking"; key: string; summary: string }
  | { kind: "assistant"; key: string; turnId: string | null; text: string; pending: boolean }
  | { kind: "steps"; key: string; turnId: string | null; steps: Step[] }
  | { kind: "draft_change"; key: string; ops: OpOut[]; changed: string[]; revAfter: number }
  /** The agent pointed the editor at something (playhead, maybe a selection). */
  | { kind: "ui_focus"; key: string; turnId: string | null; focus: UiFocusData }
  | {
      kind: "result";
      key: string;
      status: "complete" | "stopped" | "failed";
      durationMs: number;
      costUsd: number;
      tokens: number;
      /** The turn shows model output (text, a thought, a tool step), so it called the model. */
      modelCalled: boolean;
    }
  | { kind: "error"; key: string; code: string; message: string; retryable: boolean };

/** What the header shows: a live phase, "working" (inferred after a reload), or "ready". */
export type PhaseState = ChatPhase | "working" | "ready";

export type ChatView = {
  items: ChatItem[];
  phase: PhaseState;
  /** The phase is in progress (animated dot). */
  active: boolean;
  /** The turn that is queued or running, if any: Stop targets it, and sends become steers. */
  runningTurnId: string | null;
  /** Label of the tool step in progress, for the "running-tool" phase text. */
  runningLabel: string | null;
  /** The last user message (for Retry). */
  lastUser: { text: string; mentions: Mention[]; view: SentView | null } | null;
};

const TERMINAL: ReadonlySet<ChatPhase> = new Set(["complete", "stopped", "error"]);

type Turn = {
  livePhase: ChatPhase | null;
  ended: boolean;
  end: PhaseState | null;
  liveEnd: boolean;
};

export function deriveView(log: ChatLog): ChatView {
  const items: ChatItem[] = [];
  const turns = new Map<string, Turn>();
  const order: string[] = [];
  const tools = new Map<string, ToolStep>();
  const pending = new Map<string, Extract<ChatItem, { kind: "assistant" }>>();
  let lastUser: ChatView["lastUser"] = null;

  const turnOf = (id: string | null): Turn | null => {
    if (id === null) return null;
    let t = turns.get(id);
    if (!t) {
      t = { livePhase: null, ended: false, end: null, liveEnd: false };
      turns.set(id, t);
      order.push(id);
    }
    return t;
  };
  const endTurn = (t: Turn | null, end: PhaseState, source: EventSource) => {
    if (!t || t.ended) return;
    t.ended = true;
    t.end = end;
    t.liveEnd = source !== "history";
  };
  const stepsFor = (turnId: string | null, key: string): Step[] => {
    const last = items[items.length - 1];
    if (last?.kind === "steps" && last.turnId === turnId) return last.steps;
    const group: Extract<ChatItem, { kind: "steps" }> = { kind: "steps", key, turnId, steps: [] };
    items.push(group);
    return group.steps;
  };
  const pendingKey = (turnId: string | null) => turnId ?? "";

  // Turns that show model output: their usage cannot honestly be zero.
  const modelTurns = new Set<string>();
  const MODEL_OUTPUT = new Set<ChatEvent["type"]>([
    "thinking",
    "text_delta",
    "assistant",
    "tool_use",
    "subagent",
    "draft_change",
    "ui_focus",
  ]);

  for (const { key, event, source } of log.entries) {
    const turn = turnOf(event.turn_id);
    if (event.turn_id !== null && MODEL_OUTPUT.has(event.type)) modelTurns.add(event.turn_id);
    switch (event.type) {
      case "user":
        items.push({
          kind: "user",
          key,
          turnId: event.turn_id,
          text: event.data.text,
          mentions: event.data.mentions,
          view: event.data.view ?? null,
          steer: event.data.steer,
        });
        lastUser = {
          text: event.data.text,
          mentions: event.data.mentions,
          view: event.data.view ?? null,
        };
        break;
      case "phase":
        if (turn) {
          turn.livePhase = event.data.phase;
          if (TERMINAL.has(event.data.phase)) endTurn(turn, event.data.phase, source);
        }
        break;
      case "thinking":
        items.push({ kind: "thinking", key, summary: event.data.summary });
        break;
      case "text_delta": {
        const pk = pendingKey(event.turn_id);
        const open = pending.get(pk);
        if (open) open.text += event.data.delta;
        else {
          const item = {
            kind: "assistant" as const,
            key,
            turnId: event.turn_id,
            text: event.data.delta,
            pending: true,
          };
          items.push(item);
          pending.set(pk, item);
        }
        break;
      }
      case "assistant": {
        const pk = pendingKey(event.turn_id);
        const open = pending.get(pk);
        if (open) {
          open.text = event.data.text;
          open.pending = false;
          pending.delete(pk);
        } else {
          items.push({
            kind: "assistant",
            key,
            turnId: event.turn_id,
            text: event.data.text,
            pending: false,
          });
        }
        break;
      }
      case "tool_use": {
        const step: ToolStep = {
          kind: "tool",
          key,
          callId: event.data.call_id,
          tool: event.data.tool,
          label: event.data.label,
          status: "running",
          summary: null,
          frames: [],
        };
        stepsFor(event.turn_id, key).push(step);
        tools.set(event.data.call_id, step);
        break;
      }
      case "tool_result": {
        const step = tools.get(event.data.call_id);
        const patch = {
          status: event.data.ok ? ("ok" as const) : ("failed" as const),
          summary: event.data.summary || null,
          frames: event.data.frames ?? [],
        };
        if (step) Object.assign(step, patch);
        else {
          // A result without its call (should not happen): still show it.
          stepsFor(event.turn_id, key).push({
            kind: "tool",
            key,
            callId: event.data.call_id,
            tool: "",
            label: event.data.summary || "Tool",
            ...patch,
          });
        }
        break;
      }
      case "subagent": {
        const group = stepsFor(event.turn_id, key);
        const existing = group.find(
          (s): s is SubagentStep =>
            s.kind === "subagent" &&
            s.name === event.data.name &&
            s.question === event.data.question &&
            s.status === "running",
        );
        if (existing) {
          existing.status = event.data.status;
          existing.answer = event.data.answer;
        } else {
          group.push({
            kind: "subagent",
            key,
            name: event.data.name,
            question: event.data.question,
            answer: event.data.answer,
            status: event.data.status,
          });
        }
        break;
      }
      case "draft_change":
        items.push({
          kind: "draft_change",
          key,
          ops: event.data.ops,
          changed: event.data.changed,
          revAfter: event.data.rev_after,
        });
        break;
      case "ui_focus":
        items.push({ kind: "ui_focus", key, turnId: event.turn_id, focus: event.data });
        break;
      case "result":
        items.push({
          kind: "result",
          key,
          status: event.data.status,
          durationMs: event.data.duration_ms,
          costUsd: event.data.cost_usd,
          tokens: event.data.tokens,
          modelCalled: event.turn_id !== null && modelTurns.has(event.turn_id),
        });
        endTurn(
          turn,
          event.data.status === "failed"
            ? "error"
            : event.data.status === "stopped"
              ? "stopped"
              : "complete",
          source,
        );
        break;
      case "error":
        items.push({
          kind: "error",
          key,
          code: event.data.code,
          message: event.data.message,
          retryable: event.data.retryable,
        });
        endTurn(turn, "error", source);
        break;
    }
  }

  // Close whatever an ended turn left open: no spinner or caret outlives its turn.
  for (const item of items) {
    const turn = "turnId" in item && item.turnId !== null ? turns.get(item.turnId) : undefined;
    if (!turn?.ended) continue;
    if (item.kind === "assistant") item.pending = false;
    if (item.kind === "steps")
      for (const s of item.steps) if (s.status === "running") s.status = "cancelled";
  }

  const lastId = order[order.length - 1];
  const last = lastId !== undefined ? turns.get(lastId) : undefined;
  const running = last && !last.ended ? lastId : null;
  let phase: PhaseState = "ready";
  if (running && last) phase = last.livePhase ?? "working";
  else if (last?.liveEnd && last.end) phase = last.end;

  let runningLabel: string | null = null;
  if (running) {
    for (const item of items) {
      if (item.kind !== "steps" || item.turnId !== running) continue;
      for (const s of item.steps)
        if (s.status === "running") runningLabel = s.kind === "tool" ? s.label : `Asking ${s.name}`;
    }
  }

  return {
    items,
    phase,
    active: running !== null,
    runningTurnId: running,
    runningLabel,
    lastUser,
  };
}

/** Readable header text for a phase. */
export function phaseText(
  phase: PhaseState,
  runningLabel: string | null,
  stopping: boolean,
): string {
  if (stopping && !["ready", "complete", "stopped", "error"].includes(phase)) return "Stopping…";
  switch (phase) {
    case "ready":
      return "Ready";
    case "working":
      return "Working…";
    case "queued":
      return "Queued";
    case "preparing":
      return "Reading the edit…";
    case "thinking":
      return "Thinking…";
    case "running-tool":
      return runningLabel ? `${runningLabel}…` : "Using a tool…";
    case "complete":
      return "Done";
    case "stopped":
      return "Stopped";
    case "error":
      return "Something went wrong";
  }
}
