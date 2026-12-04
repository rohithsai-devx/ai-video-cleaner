import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { asSchema, fetchClient } from "@/api/client";
import { signOut } from "@/api/session";
import { streamChat, streamVideo } from "@/api/sse";
import { installTransport, transportFetch } from "@/api/transport";
import type { ChatEvent, VideoEvent } from "@/api/types";
import { putResumable, uploadRecording } from "@/api/upload";
import { mockConfig } from "../clock";
import { db } from "../db";
import { IDS, resetMocks } from "../seed";
import { MOCK_MARKER, startMocks } from "../start";

/** Smoke test: the app's own clients (fetchClient, sse, upload) through transportFetch after startMocks. */
const params = { params: { path: { video_id: IDS.sample } } };
const realFetch = globalThis.fetch;

beforeAll(async () => {
  mockConfig.latency = false;
  const info = vi.spyOn(console, "info").mockImplementation(() => {});
  await startMocks();
  expect(info.mock.calls[0]![0]).toContain(MOCK_MARKER);
  info.mockRestore();
});
beforeEach(() => resetMocks({ processing: false }));
afterAll(() => {
  installTransport(realFetch);
  globalThis.fetch = realFetch;
});

const waitFor = async (check: () => boolean, ms = 3000) => {
  const end = Date.now() + ms;
  while (!check()) {
    if (Date.now() > end) throw new Error("timed out");
    await new Promise((r) => setTimeout(r, 10));
  }
};

describe("session", () => {
  it("sets the session cookie, serves /me and signs out", async () => {
    expect(document.cookie).toContain("stepwise_session=mock");
    const me = await fetchClient.GET("/me");
    expect(me.data?.user.email).toBe("dev@stepwise.local");
    await signOut();
    expect(document.cookie).not.toContain("stepwise_session=mock");
    await fetchClient.POST("/auth/signin", { body: { email: "a@b.co", password: "x" } });
    expect(document.cookie).toContain("stepwise_session=mock");
  });
});

describe("videos and drafts", () => {
  it("lists videos newest first and gets one", async () => {
    const list = await fetchClient.GET("/videos");
    expect(list.data!.items.map((v) => v.status)).toEqual(["processing", "ready", "failed"]);
    const failed = await fetchClient.GET("/videos/{video_id}", {
      params: { path: { video_id: IDS.failed } },
    });
    expect(failed.data!.error).toMatch(/failed/);
    const missing = await fetchClient.GET("/videos/{video_id}", {
      params: { path: { video_id: "nope" } },
    });
    expect(missing.response.status).toBe(404);
  });

  it("serves the draft and answers PATCH with 200, 409 stale_rev and 422 invalid_op", async () => {
    const draft = asSchema(
      "DraftView",
      (await fetchClient.GET("/videos/{video_id}/draft", params)).data!,
    );
    expect(draft.playback.units).toHaveLength(3);
    const okRes = await fetchClient.PATCH("/videos/{video_id}/draft", {
      ...params,
      body: {
        base_rev: draft.rev,
        dry_run: false,
        ops: [{ op: "line.add", clip_id: "c2", offset: 12, text: "Done." }],
      },
    });
    expect(okRes.data).toMatchObject({ rev: 6, changed: ["l6"] });
    const stale = await fetchClient.PATCH("/videos/{video_id}/draft", {
      ...params,
      body: { base_rev: 5, dry_run: false, ops: [] },
    });
    expect(stale.response.status).toBe(409);
    expect(stale.error).toMatchObject({ code: "stale_rev", rev: 6 });
    const invalid = await fetchClient.PATCH("/videos/{video_id}/draft", {
      ...params,
      body: { base_rev: 6, dry_run: false, ops: [{ op: "zoom.delete", id: "z9" }] },
    });
    expect(invalid.response.status).toBe(422);
    expect(invalid.error).toMatchObject({ code: "invalid_op", index: 0 });
  });

  it("saves a version and checks out with 409 unsaved_changes", async () => {
    await fetchClient.PATCH("/videos/{video_id}/draft", {
      ...params,
      body: { base_rev: 5, dry_run: false, ops: [{ op: "captions.set", enabled: false }] },
    });
    const refused = await fetchClient.POST("/videos/{video_id}/draft/checkout", {
      ...params,
      body: { version_id: IDS.v1, discard: false },
    });
    expect(refused.error).toMatchObject({ code: "unsaved_changes" });
    const saved = await fetchClient.POST("/videos/{video_id}/versions", {
      ...params,
      body: { base_rev: 6, name: "No captions" },
    });
    expect(saved.response.status).toBe(201);
    expect(saved.data!.n).toBe(4);
    const versions = await fetchClient.GET("/videos/{video_id}/versions", params);
    expect(versions.data!.at(-1)).toMatchObject({
      parent_id: IDS.v2,
      summary: { captions_changed: true },
    });
  });
});

describe("streams", () => {
  it("streams draft.changed on the video stream and replays saved chat events", async () => {
    const videoEvents: VideoEvent[] = [];
    const closeVideo = streamVideo(IDS.sample, { onEvent: (e) => videoEvents.push(e) });
    const chatEvents: ChatEvent[] = [];
    const closeChat = streamChat(
      IDS.chat,
      { onEvent: (e) => chatEvents.push(e) },
      { lastEventId: "15" },
    );
    await waitFor(() => chatEvents.length === 4);
    expect(chatEvents.map((e) => e.seq)).toEqual([16, 17, 18, 19]);
    await new Promise((r) => setTimeout(r, 20));
    await fetchClient.PATCH("/videos/{video_id}/draft", {
      ...params,
      body: { base_rev: 5, dry_run: false, ops: [{ op: "voice.set", mode: "original" }] },
    });
    await waitFor(() => videoEvents.length > 0);
    expect(videoEvents[0]).toEqual({ type: "draft.changed", data: { rev: 6, by: "user" } });
    closeVideo();
    closeChat();
  });

  it("runs an agent turn over HTTP: 202, then 409 turn_running", async () => {
    const chatEvents: ChatEvent[] = [];
    const close = streamChat(
      IDS.chat,
      { onEvent: (e) => chatEvents.push(e) },
      { lastEventId: "19" },
    );
    await new Promise((r) => setTimeout(r, 20));
    const body = { text: "hello", mentions: [], steer: false };
    const first = await fetchClient.POST("/chats/{chat_id}/messages", {
      params: { path: { chat_id: IDS.chat } },
      body,
    });
    expect(first.response.status).toBe(202);
    const second = await fetchClient.POST("/chats/{chat_id}/messages", {
      params: { path: { chat_id: IDS.chat } },
      body,
    });
    expect(second.error).toMatchObject({ code: "turn_running", turn_id: first.data!.turn_id });
    await waitFor(() => chatEvents.some((e) => e.type === "phase" && e.data.phase === "queued"));
    close();
    const saved = await fetchClient.GET("/chats/{chat_id}/events", {
      params: { path: { chat_id: IDS.chat }, query: { after: 19 } },
    });
    expect(saved.data!.map((e) => e.type)).toEqual(["user"]);
  });
});

describe("upload", () => {
  it("accepts a resumable upload in chunks and confirms it", async () => {
    const blob = new Blob([new Uint8Array(10)]);
    const progress: number[] = [];
    await putResumable("/mock-upload/x/raw", blob, {
      chunkSize: 4,
      onProgress: (s) => progress.push(s),
    });
    expect(progress).toEqual([4, 8, 10]);
    const { videoId } = await uploadRecording({ blob, title: "My take", durationS: 12 });
    expect(db.videos.get(videoId)).toMatchObject({
      title: "My take",
      status: "uploaded",
      duration_s: 12,
    });
  });
});

describe("renders, shares, preferences", () => {
  it("queues a cached render, creates a share and round-trips preferences", async () => {
    const body = { version_id: IDS.v1, preset: "srt" as const };
    const r1 = await fetchClient.POST("/videos/{video_id}/renders", { ...params, body });
    const r2 = await fetchClient.POST("/videos/{video_id}/renders", { ...params, body });
    expect(r1.response.status).toBe(202);
    expect(r2.data!.render_id).toBe(r1.data!.render_id);
    const share = await fetchClient.POST("/videos/{video_id}/shares", {
      ...params,
      body: { kind: "cleaned", version_id: IDS.v2, visibility: "link", expires_at: null },
    });
    expect(share.data!.url).toBe(`${location.origin}/s/${share.data!.slug}`);
    const wid = { params: { path: { workspace_id: IDS.workspace } } };
    expect(
      (await fetchClient.GET("/workspaces/{workspace_id}/preferences", wid)).data!.voice.voice_id,
    ).toBe("coral");
    await fetchClient.PUT("/workspaces/{workspace_id}/preferences", {
      ...wid,
      body: { voice: { mode: "none", voice_id: "ash" } },
    });
    expect(
      (await fetchClient.GET("/workspaces/{workspace_id}/preferences", wid)).data!.voice,
    ).toEqual({ mode: "none", voice_id: "ash" });
    expect((await fetchClient.GET("/voices")).data!.voices.map((v) => v.id)).toEqual([
      "coral",
      "ash",
      "sage",
    ]);
  });
});

describe("fall-through", () => {
  it("sends requests no handler matches to the real fetch", async () => {
    const spy = vi.fn(async () => new Response("real"));
    globalThis.fetch = spy as unknown as typeof fetch;
    const res = await transportFetch("/voice-samples/coral.mp3");
    expect(await res.text()).toBe("real");
    expect(spy).toHaveBeenCalledOnce();
    globalThis.fetch = realFetch;
  });
});
