import { describe, expect, it } from "vitest";
import type { ChatEvent } from "@/api/types";
import {
  deriveView,
  emptyLog,
  ingest,
  phaseText,
  type ChatLog,
  type EventSource,
} from "./chat-log";

type Ev<T extends ChatEvent["type"]> = Extract<ChatEvent, { type: T }>;

function ev<T extends ChatEvent["type"]>(
  type: T,
  data: Ev<T>["data"],
  seq: number | null,
  turn: string | null = "t1",
): ChatEvent {
  return { type, data, seq, turn_id: turn, chat_id: "c1", at: "2026-12-04T00:00:00Z" } as ChatEvent;
}

const user = (seq: number, text = "hi", turn = "t1", steer = false) =>
  ev("user", { text, mentions: [], view: null, steer }, seq, turn);
const phase = (p: Ev<"phase">["data"]["phase"], turn = "t1") =>
  ev("phase", { phase: p }, null, turn);
const result = (seq: number, status: Ev<"result">["data"]["status"] = "complete", turn = "t1") =>
  ev("result", { status, duration_ms: 4200, cost_usd: 0.03, tokens: 5100 }, seq, turn);

function build(...batches: [EventSource, ChatEvent[]][]): ChatLog {
  let log = emptyLog;
  for (const [source, events] of batches) log = ingest(log, events, source).log;
  return log;
}

describe("ingest", () => {
  it("sorts history by seq and tracks the last saved seq", () => {
    const log = build(["history", [user(3), user(1), user(2)]]);
    expect(log.entries.map((e) => e.event.seq)).toEqual([1, 2, 3]);
    expect(log.lastSeq).toBe(3);
  });

  it("drops saved events it already has and reports only new ones", () => {
    const first = ingest(emptyLog, [user(1), user(2)], "history").log;
    const r = ingest(first, [user(2), user(3), phase("thinking")], "stream");
    expect(r.added.map((e) => e.seq)).toEqual([3, null]);
    expect(r.log.entries).toHaveLength(4);
    const again = ingest(r.log, [user(3)], "stream");
    expect(again.added).toEqual([]);
    expect(again.log).toBe(r.log);
  });

  it("keeps every live event (seq null), even identical ones", () => {
    const d = ev("text_delta", { delta: "a" }, null);
    const log = build(["stream", [d, d]]);
    expect(log.entries).toHaveLength(2);
    expect(new Set(log.entries.map((e) => e.key)).size).toBe(2);
  });

  it("dedupes the locally accepted user message against its streamed copy", () => {
    const log = build(["local", [user(5, "trim it")]], ["stream", [user(5, "trim it")]]);
    expect(deriveView(log).items.filter((i) => i.kind === "user")).toHaveLength(1);
  });

  it("places a late older saved event among the saved events", () => {
    const log = build(["history", [user(1), user(3)]], ["stream", [user(2)]]);
    expect(log.entries.map((e) => e.event.seq)).toEqual([1, 2, 3]);
    expect(log.lastSeq).toBe(3);
  });
});

describe("deriveView: event types", () => {
  it("renders user messages with mentions and the steer flag", () => {
    const log = build([
      "history",
      [
        ev(
          "user",
          {
            text: "shorter",
            mentions: [{ kind: "clip", id: "c3" }],
            view: { playhead_out_t: 12, selection: { kind: "clip", ids: ["c3"] }, panel: null },
            steer: false,
          },
          1,
        ),
        user(2, "and calmer", "t1", true),
      ],
    ]);
    const items = deriveView(log).items;
    expect(items[0]).toMatchObject({ kind: "user", text: "shorter", steer: false });
    expect(items[0].kind === "user" && items[0].mentions).toEqual([{ kind: "clip", id: "c3" }]);
    expect(items[1]).toMatchObject({ kind: "user", steer: true });
    expect(items[0].kind === "user" && items[0].view).toEqual({
      playhead_out_t: 12,
      selection: { kind: "clip", ids: ["c3"] },
      panel: null,
    });
    expect(items[1].kind === "user" && items[1].view).toBeNull();
    expect(deriveView(log).lastUser).toEqual({ text: "and calmer", mentions: [], view: null });
  });

  it("shows where the agent pointed the editor (ui_focus)", () => {
    const focus = { out_t: 12, selection: { kind: "clip" as const, ids: ["c3"] }, label: "Clip 3" };
    const items = deriveView(build(["history", [user(1), ev("ui_focus", focus, 2)]])).items;
    expect(items[1]).toEqual({ kind: "ui_focus", key: "s2", turnId: "t1", focus });
  });

  it("shows thinking summaries", () => {
    const view = deriveView(build(["history", [ev("thinking", { summary: "Plan\nmore" }, 1)]]));
    expect(view.items[0]).toMatchObject({ kind: "thinking", summary: "Plan\nmore" });
  });

  it("streams text deltas into one pending bubble, then the assistant event finalizes it", () => {
    const live = build([
      "stream",
      [
        user(1),
        ev("text_delta", { delta: "Trimmed " }, null),
        ev("text_delta", { delta: "the intro" }, null),
      ],
    ]);
    const pending = deriveView(live).items[1];
    expect(pending).toMatchObject({ kind: "assistant", text: "Trimmed the intro", pending: true });

    const done = ingest(live, [ev("assistant", { text: "Trimmed the intro." }, 2)], "stream").log;
    const items = deriveView(done).items;
    expect(items.filter((i) => i.kind === "assistant")).toHaveLength(1);
    expect(items[1]).toMatchObject({
      text: "Trimmed the intro.",
      pending: false,
      key: pending.key,
    });
  });

  it("shows a saved assistant reply on its own (history replay)", () => {
    const items = deriveView(build(["history", [ev("assistant", { text: "Done." }, 1)]])).items;
    expect(items).toEqual([
      expect.objectContaining({ kind: "assistant", text: "Done.", pending: false }),
    ]);
  });

  it("groups tool calls and their results into one step list", () => {
    const log = build([
      "history",
      [
        user(1),
        ev("tool_use", { call_id: "a", tool: "get_draft", label: "Read the draft", input: {} }, 2),
        ev("tool_use", { call_id: "b", tool: "apply_ops", label: "Trim clip 1", input: {} }, 3),
        ev("tool_result", { call_id: "a", ok: true, summary: "rev 4", frames: ["f1.jpg"] }, 4),
        ev("tool_result", { call_id: "b", ok: false, summary: "overlap", frames: null }, 5),
      ],
    ]);
    const items = deriveView(log).items;
    expect(items).toHaveLength(2);
    const steps = items[1].kind === "steps" ? items[1].steps : [];
    expect(steps).toEqual([
      expect.objectContaining({
        label: "Read the draft",
        status: "ok",
        summary: "rev 4",
        frames: ["f1.jpg"],
      }),
      expect.objectContaining({
        label: "Trim clip 1",
        status: "failed",
        summary: "overlap",
        frames: [],
      }),
    ]);
  });

  it("keeps a tool step running until its result arrives", () => {
    const log = build([
      "stream",
      [
        user(1),
        ev("tool_use", { call_id: "a", tool: "render_still", label: "Render 0:12", input: {} }, 2),
      ],
    ]);
    const view = deriveView(log);
    expect(view.items[1].kind === "steps" && view.items[1].steps[0].status).toBe("running");
    expect(view.runningLabel).toBe("Render 0:12");
  });

  it("tracks a vision subagent from question to answer", () => {
    const q = { name: "vision", question: "Is the menu open at 0:41?" };
    const running = build([
      "stream",
      [user(1), ev("subagent", { ...q, status: "running", answer: null }, 2)],
    ]);
    const step = (l: ChatLog) => {
      const it = deriveView(l).items[1];
      return it.kind === "steps" ? it.steps : [];
    };
    expect(step(running)).toEqual([expect.objectContaining({ status: "running", answer: null })]);
    const done = ingest(
      running,
      [ev("subagent", { ...q, status: "done", answer: "Yes" }, 3)],
      "stream",
    ).log;
    expect(step(done)).toEqual([expect.objectContaining({ status: "done", answer: "Yes" })]);
  });

  it("shows draft changes with their ops", () => {
    const log = build([
      "history",
      [
        ev(
          "draft_change",
          {
            rev_before: 3,
            rev_after: 4,
            ops: [{ op: "clip.delete", clip_id: "c5" }],
            changed: ["c5"],
          },
          1,
        ),
      ],
    ]);
    expect(deriveView(log).items[0]).toMatchObject({
      kind: "draft_change",
      changed: ["c5"],
      revAfter: 4,
    });
  });

  it("shows result meta and errors", () => {
    const log = build([
      "history",
      [
        user(1),
        ev("error", { code: "model_down", message: "Model unavailable", retryable: true }, 2),
        user(3, "x", "t2"),
        result(4, "stopped", "t2"),
      ],
    ]);
    const items = deriveView(log).items;
    expect(items[1]).toMatchObject({
      kind: "error",
      message: "Model unavailable",
      retryable: true,
    });
    expect(items[3]).toMatchObject({
      kind: "result",
      status: "stopped",
      durationMs: 4200,
      tokens: 5100,
    });
  });

  it("closes spinners and carets when a turn ends without their result", () => {
    const log = build([
      "stream",
      [
        user(1),
        ev("tool_use", { call_id: "a", tool: "apply_ops", label: "Trim", input: {} }, 2),
        ev("text_delta", { delta: "Half" }, null),
        result(3, "stopped"),
      ],
    ]);
    const items = deriveView(log).items;
    expect(items[1].kind === "steps" && items[1].steps[0].status).toBe("cancelled");
    expect(items[2]).toMatchObject({ kind: "assistant", pending: false, text: "Half" });
  });
});

describe("deriveView: phase and running turn", () => {
  it("is ready with no turns", () => {
    expect(deriveView(emptyLog)).toMatchObject({
      phase: "ready",
      active: false,
      runningTurnId: null,
    });
  });

  it.each(["queued", "preparing", "thinking", "running-tool"] as const)(
    "follows the live %s phase while the turn runs",
    (p) => {
      const view = deriveView(build(["stream", [user(1), phase(p)]]));
      expect(view).toMatchObject({ phase: p, active: true, runningTurnId: "t1" });
    },
  );

  it.each(["complete", "stopped", "error"] as const)("ends the turn on the live %s phase", (p) => {
    const view = deriveView(build(["stream", [user(1), phase("thinking"), phase(p)]]));
    expect(view).toMatchObject({ phase: p, active: false, runningTurnId: null });
  });

  it("infers working after a reload when the last user message has no result", () => {
    const view = deriveView(build(["history", [user(1), result(2), user(3, "again", "t2")]]));
    expect(view).toMatchObject({ phase: "working", active: true, runningTurnId: "t2" });
  });

  it("is ready after a reload when the last turn finished", () => {
    expect(deriveView(build(["history", [user(1), result(2)]]))).toMatchObject({
      phase: "ready",
      runningTurnId: null,
    });
  });

  it("reports a turn that ended in this session by its result", () => {
    expect(
      deriveView(build(["history", [user(1)]], ["stream", [result(2, "stopped")]])).phase,
    ).toBe("stopped");
    expect(deriveView(build(["stream", [user(1), result(2, "failed")]])).phase).toBe("error");
    expect(deriveView(build(["stream", [user(1), result(2)]])).phase).toBe("complete");
  });

  it("ends a turn on an error event", () => {
    const view = deriveView(
      build([
        "stream",
        [user(1), ev("error", { code: "x", message: "boom", retryable: false }, 2)],
      ]),
    );
    expect(view).toMatchObject({ phase: "error", runningTurnId: null });
  });

  it("keeps a steer inside the running turn", () => {
    const view = deriveView(
      build(["stream", [user(1), phase("thinking"), user(2, "also captions", "t1", true)]]),
    );
    expect(view).toMatchObject({ phase: "thinking", runningTurnId: "t1" });
  });

  it("tracks the agent's own turn (turn 0) from its phases", () => {
    const view = deriveView(build(["stream", [phase("preparing", "t0")]]));
    expect(view).toMatchObject({ phase: "preparing", runningTurnId: "t0" });
  });
});

describe("phaseText", () => {
  it("gives each phase distinct text", () => {
    const all = [
      "ready",
      "working",
      "queued",
      "preparing",
      "thinking",
      "running-tool",
      "complete",
      "stopped",
      "error",
    ] as const;
    const texts = all.map((p) => phaseText(p, null, false));
    expect(new Set(texts).size).toBe(all.length);
    expect(phaseText("running-tool", "Trim clip 1", false)).toBe("Trim clip 1…");
  });

  it("says stopping while a stop is pending", () => {
    expect(phaseText("thinking", null, true)).toBe("Stopping…");
    expect(phaseText("stopped", null, true)).toBe("Stopped");
  });
});
