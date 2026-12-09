import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatEvent, Mention } from "@/api/types";
import { ChatColumn, type ChatColumnProps } from "./chat-column";

type Call = { method: string; path: string; body: unknown };

/** A small fake of the chat API behind globalThis.fetch, with a stream the test can push to. */
function fakeApi(opts: {
  chats?: { chat_id: string }[];
  history?: ChatEvent[];
  message?: number;
  /** The id POST /videos/v1/chats answers; it then appears in the chat list. */
  newChat?: string;
}) {
  const calls: Call[] = [];
  const chats = [...(opts.chats ?? [])];
  let push: ((e: ChatEvent) => void) | null = null;
  const enc = new TextEncoder();
  const json = (status: number, body: unknown) =>
    new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

  const handler = async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(req.url);
    const path = url.pathname.replace(/^\/api/, "");
    const body =
      req.method === "POST" ? await req.text().then((t) => (t ? JSON.parse(t) : null)) : null;
    calls.push({ method: req.method, path: `${path}${url.search}`, body });
    if (path === "/videos/v1/chats" && req.method === "GET")
      return json(
        200,
        chats.map((c) => ({
          ...c,
          title: "Chat",
          created_at: "2026-12-04T00:00:00Z",
        })),
      );
    if (path === "/videos/v1/chats") {
      const chat_id = opts.newChat ?? "c1";
      chats.push({ chat_id });
      return json(201, { chat_id });
    }
    if (path === "/chats/c1/events") return json(200, opts.history ?? []);
    if (/^\/chats\/c\d+\/events$/.test(path)) return json(200, []);
    if (path === "/chats/c1/messages") {
      if (opts.message === 409)
        return json(409, { code: "turn_running", message: "busy", turn_id: "t1" });
      return json(202, { turn_id: "t9", seq: 100 });
    }
    if (path.startsWith("/turns/")) return json(202, {});
    if (/^\/chats\/c\d+\/stream$/.test(path)) {
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          push = (e) =>
            controller.enqueue(enc.encode(`id: ${e.seq ?? ""}\ndata: ${JSON.stringify(e)}\n\n`));
          req.signal.addEventListener("abort", () => controller.error(new Error("aborted")));
        },
      });
      return new Response(stream, {
        status: 200,
        headers: { "content-type": "text/event-stream" },
      });
    }
    return json(404, { code: "not_found", message: path });
  };
  vi.stubGlobal("fetch", vi.fn(handler));
  return {
    calls,
    posts: (p: string) => calls.filter((c) => c.method === "POST" && c.path === p),
    push: (e: ChatEvent) => act(() => push?.(e)),
    streaming: () => push !== null,
  };
}

const ev = (type: ChatEvent["type"], data: unknown, seq: number | null, turn = "t1") =>
  ({ type, data, seq, turn_id: turn, chat_id: "c1", at: "2026-12-04T00:00:00Z" }) as ChatEvent;
const userEv = (seq: number, text: string) => ev("user", { text, mentions: [], steer: false }, seq);

function setup(props: Partial<ChatColumnProps> = {}) {
  const p: ChatColumnProps = {
    videoId: "v1",
    pendingMentions: [],
    onMentionsTaken: vi.fn(),
    describeMention: (m: Mention) => ("id" in m ? `Clip ${m.id}` : "range"),
    mentionOptions: () => [
      { mention: { kind: "clip", id: "c1" }, label: "Clip 1 · Intro" },
      { mention: { kind: "clip", id: "c2" }, label: "Clip 2 · Members" },
    ],
    onMentionClick: vi.fn(),
    onDraftChange: vi.fn(),
    ...props,
  };
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  // Like the editor: taking the queued mentions clears them.
  function Host() {
    const [pending, setPending] = useState(p.pendingMentions);
    return (
      <ChatColumn
        {...p}
        pendingMentions={pending}
        onMentionsTaken={() => {
          p.onMentionsTaken();
          setPending([]);
        }}
      />
    );
  }
  render(
    <QueryClientProvider client={qc}>
      <Host />
    </QueryClientProvider>,
  );
  return p;
}

const box = () => screen.getByRole("textbox", { name: "Message the editor agent" });
async function ready() {
  await waitFor(() => expect(box()).not.toBeDisabled());
}

beforeEach(() => {
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => setTimeout(() => cb(0), 0));
});
afterEach(() => vi.unstubAllGlobals());

describe("ChatColumn", () => {
  it("creates the chat on the first message and sends it", async () => {
    const api = fakeApi({});
    const p = setup({ pendingMentions: [{ kind: "clip", id: "c3" }] });
    await ready();
    expect(api.posts("/videos/v1/chats")).toHaveLength(0);
    fireEvent.change(box(), { target: { value: "Shorter please" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(api.posts("/chats/c1/messages")).toHaveLength(1));
    expect(api.posts("/videos/v1/chats")).toHaveLength(1);
    expect(api.posts("/chats/c1/messages")[0].body).toEqual({
      text: "Shorter please",
      mentions: [{ kind: "clip", id: "c3" }],
      steer: false,
    });
    await waitFor(() => expect(box()).toHaveValue(""));
    expect(p.onMentionsTaken).toHaveBeenCalled();
    expect(screen.getByText("Shorter please")).toBeInTheDocument();
    // The accepted message starts a turn: the header shows it working.
    expect(screen.getByRole("status")).toHaveTextContent("Working");
  });

  it("does not send on Shift+Enter or when empty", async () => {
    const api = fakeApi({});
    setup();
    await ready();
    fireEvent.keyDown(box(), { key: "Enter" });
    fireEvent.change(box(), { target: { value: "line one" } });
    fireEvent.keyDown(box(), { key: "Enter", shiftKey: true });
    expect(api.posts("/chats/c1/messages")).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  });

  it("fills the composer from a suggestion", async () => {
    fakeApi({});
    setup();
    await ready();
    fireEvent.click(screen.getByRole("button", { name: "Make it tighter" }));
    expect(box()).toHaveValue("Make it tighter");
  });

  it("offers Stop while a turn runs and stops it", async () => {
    const api = fakeApi({ chats: [{ chat_id: "c1" }], history: [userEv(1, "Cut the intro")] });
    setup();
    await ready();
    expect(screen.getByRole("status")).toHaveTextContent("Working");
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await waitFor(() => expect(api.posts("/turns/t1/stop")).toHaveLength(1));
    expect(screen.getByRole("status")).toHaveTextContent("Stopping");
  });

  it("sends text during a running turn as a steer", async () => {
    const api = fakeApi({ chats: [{ chat_id: "c1" }], history: [userEv(1, "Cut the intro")] });
    setup();
    await ready();
    fireEvent.change(box(), { target: { value: "keep the logo" } });
    fireEvent.click(screen.getByRole("button", { name: "Steer" }));
    await waitFor(() => expect(api.posts("/chats/c1/messages")).toHaveLength(1));
    expect(api.posts("/chats/c1/messages")[0].body).toMatchObject({
      text: "keep the logo",
      steer: true,
    });
  });

  it("offers Send as steer on 409 turn_running", async () => {
    const api = fakeApi({ chats: [{ chat_id: "c1" }], message: 409 });
    setup();
    await ready();
    fireEvent.change(box(), { target: { value: "and captions" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    const steer = await screen.findByRole("button", { name: "Send as steer" });
    expect(box()).toHaveValue("and captions");
    fireEvent.click(steer);
    await waitFor(() => expect(api.posts("/chats/c1/messages")).toHaveLength(2));
    expect(api.posts("/chats/c1/messages")[1].body).toMatchObject({
      text: "and captions",
      steer: true,
    });
  });

  it("removes a queued mention chip and hands the rest back", async () => {
    fakeApi({});
    const p = setup({
      pendingMentions: [
        { kind: "clip", id: "c3" },
        { kind: "line", id: "l1" },
      ],
    });
    await ready();
    fireEvent.click(screen.getByRole("button", { name: "Remove Clip c3" }));
    expect(p.onMentionsTaken).toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Remove Clip c3" })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove Clip l1" })).toBeInTheDocument();
  });

  it("opens the @ picker by typing and picks with the keyboard", async () => {
    const api = fakeApi({});
    setup();
    await ready();
    fireEvent.change(box(), { target: { value: "fix @", selectionStart: 5 } });
    expect(screen.getByRole("listbox", { name: "Mention an item" })).toBeInTheDocument();
    fireEvent.keyDown(box(), { key: "ArrowDown" });
    expect(screen.getByRole("option", { name: "Clip 2 · Members" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.keyDown(box(), { key: "Enter" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box()).toHaveValue("fix ");
    expect(screen.getByRole("button", { name: "Remove Clip c2" })).toBeInTheDocument();
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(api.posts("/chats/c1/messages")).toHaveLength(1));
    expect(api.posts("/chats/c1/messages")[0].body).toMatchObject({
      text: "fix",
      mentions: [{ kind: "clip", id: "c2" }],
    });
  });

  it("opens the picker from the @ button and closes it with Escape", async () => {
    fakeApi({});
    setup();
    await ready();
    fireEvent.click(screen.getByRole("button", { name: /Mention a clip/ }));
    expect(box()).toHaveValue("@");
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    fireEvent.keyDown(box(), { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("calls onDraftChange for live draft changes only", async () => {
    const change = (seq: number, id: string) =>
      ev(
        "draft_change",
        {
          rev_before: seq,
          rev_after: seq + 1,
          ops: [{ op: "clip.delete", clip_id: id }],
          changed: [id],
        },
        seq,
      );
    const api = fakeApi({
      chats: [{ chat_id: "c1" }],
      history: [userEv(1, "go"), change(2, "c5")],
    });
    const p = setup();
    await ready();
    await waitFor(() => expect(api.streaming()).toBe(true));
    expect(api.calls.find((c) => c.path === "/chats/c1/stream")).toBeTruthy();
    expect(p.onDraftChange).not.toHaveBeenCalled();
    api.push(change(2, "c5")); // replayed saved event: a duplicate
    api.push(change(3, "c6"));
    await waitFor(() => expect(p.onDraftChange).toHaveBeenCalledWith(["c6"], 4));
    expect(p.onDraftChange).toHaveBeenCalledTimes(1);
    expect(screen.getAllByText(/Changed 1 item/)).toHaveLength(2);
  });

  it("streams a reply and shows phases from the stream", async () => {
    const api = fakeApi({ chats: [{ chat_id: "c1" }], history: [userEv(1, "go")] });
    setup();
    await ready();
    await waitFor(() => expect(api.streaming()).toBe(true));
    api.push(ev("phase", { phase: "thinking" }, null));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Thinking"));
    api.push(ev("text_delta", { delta: "Trimmed " }, null));
    api.push(ev("text_delta", { delta: "it." }, null));
    await screen.findByText("Trimmed it.");
    api.push(ev("phase", { phase: "running-tool" }, null));
    api.push(
      ev("tool_use", { call_id: "a", tool: "get_draft", label: "Read the draft", input: {} }, 3),
    );
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Read the draft…"));
    expect(screen.getByRole("status")).not.toHaveTextContent("Done");
    api.push(
      ev("result", { status: "complete", duration_ms: 1000, cost_usd: 0.01, tokens: 900 }, 4),
    );
    api.push(ev("phase", { phase: "complete" }, null));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Done"));
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });

  it("retries the last message after a retryable error", async () => {
    const api = fakeApi({
      chats: [{ chat_id: "c1" }],
      history: [
        userEv(1, "make it tighter"),
        ev("error", { code: "llm", message: "Model busy", retryable: true }, 2),
      ],
    });
    setup();
    await ready();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(api.posts("/chats/c1/messages")).toHaveLength(1));
    expect(api.posts("/chats/c1/messages")[0].body).toEqual({
      text: "make it tighter",
      mentions: [],
      steer: false,
    });
  });

  const done = [
    userEv(1, "Old ask"),
    ev("result", { status: "complete", duration_ms: 1, cost_usd: 0, tokens: 0 }, 2),
  ];

  it("starts a new chat from the button and keeps the old one readable", async () => {
    const api = fakeApi({ chats: [{ chat_id: "c1" }], history: done, newChat: "c2" });
    setup();
    expect(await screen.findByText("Old ask")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    await waitFor(() => expect(screen.queryByText("Old ask")).not.toBeInTheDocument());
    expect(api.posts("/videos/v1/chats")).toHaveLength(1);
    expect(api.posts("/chats/c1/messages")).toHaveLength(0);
    const picker = await screen.findByRole("combobox", { name: "Chat session" });
    expect(picker).toHaveValue("c2");
    fireEvent.change(picker, { target: { value: "c1" } });
    expect(await screen.findByText("Old ask")).toBeInTheDocument();
  });

  it("/new starts a new chat instead of sending a message", async () => {
    const api = fakeApi({ chats: [{ chat_id: "c1" }], history: done, newChat: "c2" });
    setup();
    await screen.findByText("Old ask");
    await ready();
    fireEvent.change(box(), { target: { value: "/new" } });
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(api.posts("/videos/v1/chats")).toHaveLength(1));
    await waitFor(() => expect(screen.queryByText("Old ask")).not.toBeInTheDocument());
    expect(api.calls.filter((c) => c.path.endsWith("/messages"))).toHaveLength(0);
    expect(box()).toHaveValue("");
  });

  it("shows the real cost and tokens under a turn that called the model", async () => {
    const result = (seq: number, cost_usd: number, tokens: number, turn: string) =>
      ev("result", { status: "complete", duration_ms: 900, cost_usd, tokens }, seq, turn);
    fakeApi({
      chats: [{ chat_id: "c1" }],
      history: [
        userEv(1, "Trim the intro"),
        ev("assistant", { text: "Trimmed." }, 2),
        result(3, 0.00617, 1234, "t1"),
        // Saved before usage was recorded: it called the model, so zero would be false.
        ev("user", { text: "And the outro", mentions: [], steer: false }, 4, "t2"),
        ev("assistant", { text: "Done." }, 5, "t2"),
        result(6, 0, 0, "t2"),
        // Stopped before the model ran: zero is the truth.
        ev("user", { text: "Wait", mentions: [], steer: false }, 7, "t3"),
        result(8, 0, 0, "t3"),
      ],
    });
    setup();
    expect(await screen.findByText("0.9s · $0.0062 · 1.2k tokens")).toBeInTheDocument();
    expect(screen.getByText("0.9s · usage not recorded")).toBeInTheDocument();
    expect(screen.getAllByText(/\$0\.00 · 0 tokens/)).toHaveLength(1);
  });
});
