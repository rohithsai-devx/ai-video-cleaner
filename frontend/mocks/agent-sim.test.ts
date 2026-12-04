import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatEvent, VideoEvent } from "@/api/types";
import { describeMention, postMessage, shorten, stopTurn } from "./agent-sim";
import { chatBus, videoBus } from "./bus";
import { mockConfig } from "./clock";
import { db } from "./db";
import { IDS, resetMocks } from "./seed";

const SAVED = new Set([
  "user",
  "thinking",
  "assistant",
  "tool_use",
  "tool_result",
  "draft_change",
  "ui_focus",
  "subagent",
  "result",
  "error",
]);
let events: ChatEvent[];
let videoEvents: VideoEvent[];

beforeEach(() => {
  vi.useFakeTimers();
  mockConfig.latency = false;
  resetMocks({ processing: false });
  events = [];
  videoEvents = [];
  chatBus(IDS.chat).subscribe((e) => events.push(e));
  videoBus(IDS.sample).subscribe((e) => videoEvents.push(e));
});
afterEach(() => vi.useRealTimers());

const label = (e: ChatEvent) => (e.type === "phase" ? `phase:${e.data.phase}` : e.type);
const run = () => vi.advanceTimersByTimeAsync(20_000);
const send = (text: string, extra: Partial<Parameters<typeof postMessage>[1]> = {}) =>
  postMessage(IDS.chat, { text, mentions: [], steer: false, ...extra });

describe("a turn with edits", () => {
  it("emits phases, tools, a vision subagent, draft_change, text and result in order", async () => {
    const res = send("Make this shorter", { mentions: [{ kind: "line", id: "l2" }] });
    expect(res).toMatchObject({ kind: "accepted", seq: 20 });
    await run();
    const order = events
      .map(label)
      .filter((t, i, a) => t !== "text_delta" || a[i - 1] !== "text_delta");
    expect(order).toEqual([
      "user",
      "phase:queued",
      "phase:preparing",
      "phase:thinking",
      "thinking",
      "phase:running-tool",
      "tool_use",
      "subagent",
      "subagent",
      "tool_result",
      "phase:running-tool",
      "tool_use",
      "tool_result",
      "draft_change",
      "ui_focus",
      "phase:thinking",
      "text_delta",
      "assistant",
      "result",
      "phase:complete",
    ]);
    const look = events.find((e) => e.type === "tool_result" && e.data.frames)!;
    expect(look.type === "tool_result" && look.data.frames!.length).toBeGreaterThan(0);
    const change = events.find((e) => e.type === "draft_change")!;
    expect(change.type === "draft_change" && change.data).toMatchObject({
      rev_before: 5,
      rev_after: 6,
      changed: ["l2"],
    });
    expect(db.drafts.get(IDS.sample)!.doc.lines[1]!.text).toBe(
      shorten("Type Sales By Region and press Enter."),
    );
    expect(videoEvents).toContainEqual({ type: "draft.changed", data: { rev: 6, by: "agent" } });
  });

  it("saves only saved types, with increasing seq; phase and text_delta are live with seq null", async () => {
    send("tighten the intro");
    await run();
    for (const e of events) {
      if (SAVED.has(e.type)) expect(e.seq).not.toBeNull();
      else expect(e.seq).toBeNull();
    }
    const chat = db.chats.get(IDS.chat)!;
    expect(chat.events.every((e) => SAVED.has(e.type))).toBe(true);
    const seqs = chat.events.map((e) => e.seq!);
    expect(seqs).toEqual([...seqs].sort((a, b) => a - b));
    const text = events
      .filter((e) => e.type === "text_delta")
      .map((e) => (e.type === "text_delta" ? e.data.delta : ""))
      .join("");
    const assistant = chat.events.at(-2)!;
    expect(assistant.type === "assistant" && assistant.data.text).toBe(text);
  });

  it("resolves mentions to readable text in the reply", async () => {
    send("remove this", { mentions: [{ kind: "clip", id: "c2" }] });
    await run();
    const a = events.find((e) => e.type === "assistant")!;
    expect(a.type === "assistant" && a.data.text).toContain('"Open Sales By Category" (1:08-1:27)');
    expect(db.drafts.get(IDS.sample)!.doc.clips.map((c) => c.id)).toEqual(["c1", "c3"]);
    expect(describeMention(db.drafts.get(IDS.sample)!.doc, { kind: "range", src: [60, 75] })).toBe(
      "the range 1:00-1:15",
    );
  });

  it("routes zoom, captions and voice keywords to ops", async () => {
    send("zoom in on this", { mentions: [{ kind: "clip", id: "c2" }] });
    await run();
    expect(db.drafts.get(IDS.sample)!.doc.effects.zooms).toHaveLength(2);
    send("captions bold at the top");
    await run();
    expect(db.drafts.get(IDS.sample)!.doc.captions).toMatchObject({
      style: "bold",
      position: "top",
    });
    send("use the sage voice");
    await run();
    expect(db.drafts.get(IDS.sample)!.doc.voice).toEqual({ mode: "ai", voice_id: "sage" });
  });

  it("answers anything else with no ops", async () => {
    send("hello there");
    await run();
    expect(events.some((e) => e.type === "draft_change" || e.type === "tool_use")).toBe(false);
    expect(events.at(-1)).toMatchObject({ type: "phase", data: { phase: "complete" } });
  });
});

describe("concurrency", () => {
  it("refuses a second message with turn_running, accepts a steer and acknowledges it", async () => {
    const first = send("make it shorter");
    const turnId = first.kind === "accepted" ? first.turn_id : "";
    expect(send("and another thing")).toEqual({ kind: "turn_running", turn_id: turnId });
    const steer = send("keep the word Region", { steer: true });
    expect(steer).toMatchObject({ kind: "accepted", turn_id: turnId });
    const user = events.filter((e) => e.type === "user").at(-1)!;
    expect(user.type === "user" && user.data.steer).toBe(true);
    await run();
    expect(
      events.some((e) => e.type === "thinking" && e.data.summary.includes("keep the word Region")),
    ).toBe(true);
  });

  it("stop ends before the next step, keeps applied ops, emits result stopped and phase stopped", async () => {
    const res = send("remove this", { mentions: [{ kind: "clip", id: "c3" }] });
    const turnId = res.kind === "accepted" ? res.turn_id : "";
    // run until the edit lands, then stop
    for (let i = 0; i < 50 && !events.some((e) => e.type === "draft_change"); i++) {
      await vi.advanceTimersByTimeAsync(100);
    }
    expect(stopTurn(turnId)).toBe(true);
    await run();
    expect(events.at(-2)).toMatchObject({ type: "result", data: { status: "stopped" } });
    expect(events.at(-1)).toMatchObject({ type: "phase", data: { phase: "stopped" } });
    expect(events.some((e) => e.type === "assistant")).toBe(false);
    expect(db.drafts.get(IDS.sample)!.doc.clips).toHaveLength(2);
    expect(send("next").kind).toBe("accepted");
  });

  it("/error ends with a retryable error event and phase error", async () => {
    send("please /error");
    await run();
    expect(events.at(-2)).toMatchObject({ type: "error", data: { retryable: true } });
    expect(events.at(-1)).toMatchObject({ type: "phase", data: { phase: "error" } });
    expect(send("try again").kind).toBe("accepted");
  });
});
