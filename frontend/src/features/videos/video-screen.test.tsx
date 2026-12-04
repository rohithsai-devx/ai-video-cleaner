import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mock = vi.hoisted(() => ({
  video: {
    id: "v1",
    workspace_id: "w1",
    title: "Demo",
    status: "uploaded" as string,
    created_at: "2026-12-04T00:00:00Z",
    duration_s: 60 as number | null,
    width: 1920 as number | null,
    height: 1080 as number | null,
    playback_url: null as string | null,
    poster_url: null as string | null,
  },
}));

vi.mock("@/api/client", () => ({
  $api: {
    useQuery: () => ({ isPending: false, isError: false, data: mock.video }),
  },
}));

import { VideoScreen } from "./video-screen";

function renderScreen(renderShare?: (video: unknown) => ReactNode) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <VideoScreen id="v1" renderShare={renderShare} />
    </QueryClientProvider>,
  );
}

describe("VideoScreen", () => {
  beforeEach(() => {
    Object.assign(mock.video, { status: "uploaded", duration_s: 60, playback_url: null });
  });

  it("shows the original label, duration and dimensions", () => {
    renderScreen();
    expect(screen.getByText("Original recording")).toBeInTheDocument();
    expect(screen.getByText("1:00 · 1920 × 1080")).toBeInTheDocument();
  });

  it("plays the recording and passes the video to the share slot", () => {
    mock.video.playback_url = "/raw.webm";
    const renderShare = vi.fn(() => <div>Share slot</div>);
    const { container } = renderScreen(renderShare);
    expect(container.querySelector("video")).toHaveAttribute("src", "/raw.webm");
    expect(renderShare).toHaveBeenCalledWith(mock.video);
    expect(screen.getByText("Share slot")).toBeInTheDocument();
  });

  it("shows no share slot until the recording can play", () => {
    const renderShare = vi.fn(() => <div>Share slot</div>);
    renderScreen(renderShare);
    expect(renderShare).not.toHaveBeenCalled();
    expect(screen.getByText("Video is not available yet")).toBeInTheDocument();
  });

  it("shows the player error copy when playback fails", () => {
    mock.video.playback_url = "/raw.webm";
    const { container } = renderScreen();
    fireEvent.error(container.querySelector("video")!);
    expect(screen.getByText("Could not load this video.")).toBeInTheDocument();
  });
});
