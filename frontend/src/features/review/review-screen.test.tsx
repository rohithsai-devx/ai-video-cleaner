import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import demo from "../../../e2e/fixtures/proposal-demo.json";
import type { components } from "@/api/generated/schema";

type View = components["schemas"]["ProposalView"];
type Poll = (query: { state: { data: View } }) => number | false;
const mock = vi.hoisted(() => ({
  view: {} as View,
  poll: undefined as Poll | undefined,
  post: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/api/client", () => ({
  asSchema: (_name: string, data: unknown) => data,
  fetchClient: { POST: mock.post },
  $api: {
    queryOptions: (_method: string, path: string) => ({ queryKey: [path] }),
    useQuery: (
      _method: string,
      path: string,
      _params: unknown,
      options?: { refetchInterval?: Poll },
    ) => {
      if (path === "/runs/{run_id}/proposal") {
        mock.poll = options?.refetchInterval;
        return { data: mock.view, refetch: vi.fn() };
      }
      if (path === "/runs/{run_id}")
        return { data: { status: "awaiting_review", voice: "ai", video_id: "video-1" } };
      if (path === "/videos/{video_id}")
        return { data: { title: "Review", duration_s: 372, original_url: "/recording.mp4" } };
      return { data: { voices: [] } };
    },
  },
}));

import { ReviewScreen } from "./review-screen";

function renderReview() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const element = (
    <QueryClientProvider client={client}>
      <ReviewScreen id="run-1" />
    </QueryClientProvider>
  );
  return render(element);
}

describe("review voice updates", () => {
  beforeEach(() => {
    mock.view = structuredClone(demo) as unknown as View;
    mock.view.waveform_url = null;
    mock.view.preview = {
      voice: "ai",
      units: [
        {
          pieces: [{ src: [0, 10], speed: 1, freeze_s: 0 }],
          audio: "clip",
          block_id: "b1",
          seconds: 10,
        },
      ],
      clips: { b1: { url: "/voice/old.wav?signature=1", duration_s: 10 } },
      failed_blocks: [],
      original_audio_url: "/audio.wav",
    };
    mock.post.mockReset().mockResolvedValue({ response: { ok: true } });
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);
  });

  it("plays the replacement clip for the same block and reuses clips across URL signing", () => {
    const { rerender } = renderReview();
    const audio = screen.getByTestId("voice-audio");
    expect(audio).toHaveAttribute("src", "/voice/old.wav?signature=1");
    mock.view = {
      ...mock.view,
      preview: {
        ...mock.view.preview!,
        clips: { b1: { url: "/voice/new.wav?signature=2", duration_s: 10 } },
      },
    };
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <ReviewScreen id="run-1" />
      </QueryClientProvider>,
    );
    expect(audio).toHaveAttribute("src", "/voice/new.wav?signature=2");
    mock.view = {
      ...mock.view,
      preview: {
        ...mock.view.preview!,
        clips: { b1: { url: "/voice/new.wav?signature=3", duration_s: 10 } },
      },
    };
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <ReviewScreen id="run-1" />
      </QueryClientProvider>,
    );
    expect(audio).toHaveAttribute("src", "/voice/new.wav?signature=2");
  });

  it("polls a retried failure until it becomes ready or fails again", async () => {
    mock.view.preview = {
      ...mock.view.preview!,
      clips: { b1: null },
      failed_blocks: ["b1"],
      failure_counts: { b1: 1 },
    };
    renderReview();
    expect(mock.poll?.({ state: { data: mock.view } })).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(mock.poll?.({ state: { data: mock.view } })).toBe(2000));
    const failedAgain = {
      ...mock.view,
      preview: { ...mock.view.preview!, failure_counts: { b1: 2 } },
    };
    expect(mock.poll?.({ state: { data: failedAgain } })).toBe(false);
    const ready = {
      ...mock.view,
      preview: {
        ...mock.view.preview!,
        clips: { b1: { url: "/voice/new.wav", duration_s: 10 } },
        failed_blocks: [],
        failure_counts: {},
      },
    };
    expect(mock.poll?.({ state: { data: ready } })).toBe(false);
  });
});
