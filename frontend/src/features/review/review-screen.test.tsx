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
  put: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/api/client", () => ({
  asSchema: (_name: string, data: unknown) => data,
  fetchClient: { POST: mock.post, PUT: mock.put },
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

/** One blocking check issue, as the backend sends it (field ids never reach the user). */
function checkIssue() {
  return {
    issue_id: "length_fit:block_2",
    where: "block_2",
    span: [10, 46],
    problem: "26.5 s of narration for 13.5–24.5 s of picture.",
    evidence: "",
    fix: "Shorten this narration.",
    source: "check",
    check: "length_fit",
    structural: false,
  } as components["schemas"]["Issue"];
}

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
    mock.put.mockReset();
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => undefined);
  });

  it("explains when review questions could not be generated", () => {
    mock.view.proposal.flags = ["spot_generation_failed"];
    renderReview();
    expect(screen.getByText(/could not prepare review questions/)).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^Script$/ })).toBeInTheDocument();
  });

  it("keeps a refused edit without directing the user to nonexistent issue cards", async () => {
    mock.view.proposal.issues = [];
    mock.put.mockResolvedValue({
      response: { status: 422 },
      error: { detail: [{ msg: "Input should be valid" }] },
    });
    renderReview();
    fireEvent.click(screen.getByRole("tab", { name: /^Script$/ }));
    const input = screen.getByRole("textbox", { name: /Script block 1/ });
    fireEvent.change(input, { target: { value: "My unsaved edit" } });
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    await screen.findByText("These edits could not be saved. Your changes are still here.");
    expect(input).toHaveValue("My unsaved edit");
    expect(
      screen.queryByText("Some problems block this. See the cards under Needs you."),
    ).not.toBeInTheDocument();
  });

  it("shows the backend's message for a refused save and keeps the draft", async () => {
    mock.view.proposal.issues = [];
    mock.put.mockResolvedValue({
      response: { status: 422 },
      error: {
        detail: {
          code: "open_issues",
          message:
            "1 issue still needs a fix before this video can be made. See the cards in review.",
          count: 1,
        },
      },
    });
    renderReview();
    fireEvent.click(screen.getByRole("tab", { name: /^Script$/ }));
    const input = screen.getByRole("textbox", { name: /Script block 1/ });
    fireEvent.change(input, { target: { value: "My unsaved edit" } });
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    await screen.findByText(
      "1 issue still needs a fix before this video can be made. See the cards in review.",
    );
    expect(input).toHaveValue("My unsaved edit");
  });

  it("explains a refused trust-rule edit without ids or check names", async () => {
    mock.view.proposal.issues = [];
    mock.put.mockResolvedValue({
      response: { status: 422 },
      error: {
        detail: "edit changes fields outside the trust rule: script.blocks[block_2].block_id",
      },
    });
    renderReview();
    fireEvent.click(screen.getByRole("tab", { name: /^Script$/ }));
    const input = screen.getByRole("textbox", { name: /Script block 1/ });
    fireEvent.change(input, { target: { value: "My unsaved edit" } });
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    await screen.findByText(
      "These edits change something that cannot be edited in review. Your changes are still here.",
    );
    expect(input).toHaveValue("My unsaved edit");
    expect(screen.queryByText(/script\.blocks/)).not.toBeInTheDocument();
    expect(screen.queryByText(/block_id/)).not.toBeInTheDocument();
  });

  it("names the reason the Render video button is disabled", () => {
    mock.view.proposal.issues = [checkIssue()];
    renderReview();
    expect(screen.getByRole("button", { name: "Render video" })).toBeDisabled();
    expect(
      screen.getByText("1 problem blocks rendering. Fix them from the cards under Needs you."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /^Script$/ }));
    fireEvent.change(screen.getByRole("textbox", { name: /Script block 1/ }), {
      target: { value: "My unsaved edit" },
    });
    expect(screen.getByText("Save your edits to render this version.")).toBeInTheDocument();
    expect(
      screen.queryByText("1 problem blocks rendering. Fix them from the cards under Needs you."),
    ).not.toBeInTheDocument();
  });

  it("explains the Fix with AI gate on a dirty draft", () => {
    mock.view.proposal.issues = [checkIssue()];
    renderReview();
    const fixButton = screen.getByRole("button", { name: "Fix with AI: 0:10-0:46" });
    expect(fixButton).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Shorten the narration" }));
    expect(screen.getByText("Save your edits first to use Fix with AI.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Fix with AI: 0:10-0:46" })).toBeDisabled();
  });

  it("shows the draft's problem cards while edits are unsaved", async () => {
    mock.view.proposal.issues = [];
    mock.post.mockResolvedValue({
      response: { ok: true },
      data: {
        units: mock.view.preview!.units,
        issues: [
          {
            issue_id: "clean_only:block_1",
            where: "block_1",
            span: [0, 12],
            problem: "This line is not what was said in the recording.",
            evidence: "",
            fix: "Use only the words spoken here.",
            source: "check",
            check: "clean_only",
            structural: false,
          } as components["schemas"]["Issue"],
        ],
      },
    });
    renderReview();
    expect(
      screen.queryByText("This line is not what was said in the recording."),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Shorten the narration" }));
    expect(
      await screen.findByText("This line is not what was said in the recording."),
    ).toBeInTheDocument();
    expect(screen.getByText(/1 problem is listed under Needs you\./)).toBeInTheDocument();
    // A dirty draft never sends its issue ids to Fix with AI; save comes first.
    expect(screen.getByRole("button", { name: "Fix with AI: 0:00-0:12" })).toBeDisabled();
    expect(screen.getByText("Save your edits first to use Fix with AI.")).toBeInTheDocument();
  });

  it("does not say Nothing needs you while a blocking issue is shown", () => {
    mock.view.spots = [];
    mock.view.proposal.issues = [
      {
        issue_id: "length_fit:block_2",
        where: "block_2",
        span: [10, 46],
        problem: "26.5 s of narration for 13.5–24.5 s of picture.",
        evidence: "",
        fix: "Shorten this narration.",
        source: "check",
        check: "length_fit",
        structural: false,
      },
    ];
    renderReview();
    expect(screen.getByText("26.5 s of narration for 13.5–24.5 s of picture.")).toBeInTheDocument();
    expect(screen.queryByText("Nothing needs you.")).not.toBeInTheDocument();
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
