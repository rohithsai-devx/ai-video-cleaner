import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Video, VideoEvent } from "@/api/types";

const stream = vi.hoisted(() => ({
  handlers: null as null | {
    onEvent: (e: VideoEvent, id: string | null) => void;
    onState?: (s: "open" | "reconnecting" | "closed") => void;
  },
  close: vi.fn(),
  opened: [] as string[],
}));

vi.mock("@/api/sse", () => ({
  streamVideo: (id: string, handlers: typeof stream.handlers) => {
    stream.opened.push(id);
    stream.handlers = handlers;
    return stream.close;
  },
}));

import { ProcessingScreen } from "./processing-screen";

const video: Video = {
  id: "v1",
  workspace_id: "w1",
  title: "Billing demo",
  status: "processing",
  intent: "For the support team",
  settings: null,
  capture_surface: "browser",
  created_at: "2026-12-04T00:00:00Z",
  updated_at: "2026-12-04T00:00:00Z",
  duration_s: 60,
  error: null,
  failed_runs: [],
  fps: null,
  head_version_n: null,
  width: 1920,
  height: 1080,
  original_download_url: null,
  playback_url: null,
  poster_url: "/poster.jpg",
};

function renderScreen(v: Video) {
  const qc = new QueryClient();
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  const utils = render(
    <QueryClientProvider client={qc}>
      <ProcessingScreen video={v} />
    </QueryClientProvider>,
  );
  return { ...utils, invalidate };
}

describe("ProcessingScreen", () => {
  beforeEach(() => {
    stream.handlers = null;
    stream.opened = [];
    stream.close.mockClear();
  });

  it("shows progress steps, the poster and the intent", () => {
    const { container } = renderScreen(video);
    expect(screen.getByRole("heading", { name: "Preparing your video" })).toBeInTheDocument();
    expect(screen.getByText("Prepare").closest("li")).toHaveAttribute("aria-current", "step");
    expect(screen.getByText(/Transcribing your narration/)).toBeInTheDocument();
    expect(container.querySelector("img")).toHaveAttribute("src", "/poster.jpg");
    expect(screen.getByText("For the support team")).toBeInTheDocument();
  });

  it("refetches the video on a status event and when the stream opens, and closes on unmount", () => {
    const { invalidate, unmount } = renderScreen(video);
    expect(stream.opened).toEqual(["v1"]);
    stream.handlers!.onEvent(
      { type: "video.status", data: { status: "drafting", stage: null } } as VideoEvent,
      "1",
    );
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["get", "/videos/{video_id}"] });
    invalidate.mockClear();
    stream.handlers!.onEvent({ type: "draft.changed" } as unknown as VideoEvent, "2");
    expect(invalidate).not.toHaveBeenCalled();
    stream.handlers!.onState?.("open");
    expect(invalidate).toHaveBeenCalledTimes(1);
    unmount();
    expect(stream.close).toHaveBeenCalled();
  });

  it("shows the error and a way back when the video failed, without streaming", () => {
    renderScreen({ ...video, status: "failed", error: "The recording has no audio." });
    expect(screen.getByRole("alert")).toHaveTextContent("The recording has no audio.");
    expect(screen.getByRole("link", { name: "Back to library" })).toHaveAttribute(
      "href",
      "/library",
    );
    expect(stream.opened).toEqual([]);
  });

  it("falls back to a generic message when a failed video has no error", () => {
    renderScreen({ ...video, status: "failed", error: null });
    expect(screen.getByRole("alert")).toHaveTextContent(/went wrong/);
  });
});
