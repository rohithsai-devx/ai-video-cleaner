import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import demo from "../../../e2e/fixtures/proposal-demo.json";
import type { components } from "@/api/generated/schema";
import type { RunEvent } from "@/api/events";

type View = components["schemas"]["ProposalView"];
type Poll = (query: { state: { data: View } }) => number | false;
const mock = vi.hoisted(() => ({
  view: {} as View,
  poll: undefined as Poll | undefined,
  post: vi.fn(),
  put: vi.fn(),
  run: {} as Record<string, unknown>,
  emit: undefined as ((event: RunEvent) => void) | undefined,
}));

vi.mock("@/api/events", () => ({
  openRunEvents: (_runId: string, handlers: { onEvent: (event: RunEvent) => void }) => {
    mock.emit = handlers.onEvent;
    return () => undefined;
  },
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
      if (path === "/runs/{run_id}") return { data: mock.run };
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
          audio_offset: 0,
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
    mock.run = { status: "awaiting_review", voice: "ai", video_id: "video-1" };
    mock.emit = undefined;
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
      screen.getByText("1 problem blocks rendering. Fix it from the cards under Needs you."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /^Script$/ }));
    fireEvent.change(screen.getByRole("textbox", { name: /Script block 1/ }), {
      target: { value: "My unsaved edit" },
    });
    expect(screen.getByText("Save your edits to render this version.")).toBeInTheDocument();
    expect(
      screen.queryByText("1 problem blocks rendering. Fix it from the cards under Needs you."),
    ).not.toBeInTheDocument();
  });

  it("shows the length that will render, which AI narration can stretch past the cut plan", () => {
    // The plan keeps 10 s of picture, but the fitted units run 14 s because the narration is longer.
    mock.view.preview!.units = [{ ...mock.view.preview!.units[0], seconds: 14 }];
    renderReview();
    expect(screen.getByText(/→ 0:14/)).toBeInTheDocument();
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
        items: [],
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

  it("treats line clips as their block: no polling for a failed block, retry sends block ids", async () => {
    mock.view.preview = {
      ...mock.view.preview!,
      clips: { "b1#0": { url: "/voice/l0.wav", duration_s: 3 }, "b1#1": null },
      failed_blocks: ["b1"],
      failure_counts: { b1: 1 },
    };
    renderReview();
    expect(mock.poll?.({ state: { data: mock.view } })).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(mock.post).toHaveBeenCalledWith(
        "/runs/{run_id}/voice/retry",
        expect.objectContaining({ body: { block_ids: ["b1"] } }),
      ),
    );
    await waitFor(() => expect(mock.poll?.({ state: { data: mock.view } })).toBe(2000));
    const pending = {
      ...mock.view,
      preview: {
        ...mock.view.preview!,
        clips: { "b1#0": { url: "/voice/l0.wav", duration_s: 3 }, "b1#1": null },
        failed_blocks: [],
        failure_counts: {},
      },
    };
    expect(mock.poll?.({ state: { data: pending } })).toBe(2000);
  });
});

function draftIssue(problem: string) {
  return { ...checkIssue(), issue_id: `clean_only:${problem}`, problem, span: [0, 12] };
}

function atVersion(version: number) {
  mock.view = { ...mock.view, proposal: { ...mock.view.proposal, version } };
}

function editScript(text: string) {
  fireEvent.click(screen.getByRole("tab", { name: /^Script$/ }));
  fireEvent.change(screen.getByRole("textbox", { name: /Script block 1/ }), {
    target: { value: text },
  });
}

describe("review fix job", () => {
  beforeEach(() => {
    mock.view = structuredClone(demo) as unknown as View;
    mock.view.waveform_url = null;
    mock.view.proposal.issues = [];
    mock.post.mockReset().mockResolvedValue({ response: { ok: true, status: 200 } });
    mock.put.mockReset().mockImplementation(async () => {
      atVersion(mock.view.proposal.version + 1);
      return { response: { status: 200 }, data: mock.view };
    });
    mock.run = { status: "awaiting_review", voice: "original", video_id: "video-1" };
    mock.emit = undefined;
  });

  it("B1-1: lands a fix that finishes after a remount, editable, and saves on top of it", async () => {
    mock.run.status = "fixing";
    renderReview();
    expect(screen.getByRole("button", { name: "Save edits" })).toBeDisabled();
    atVersion(2);
    mock.run = {
      ...mock.run,
      status: "awaiting_review",
      last_fix: { status: "landed", base_version: 1, version: 2, message: "" },
    };
    act(() =>
      mock.emit?.({
        type: "run.proposal_ready",
        data: { version: 2, flags: [], auto_approved: false },
      }),
    );
    expect(await screen.findByText("Version 2")).toBeInTheDocument();
    expect(await screen.findByText("Fixed by AI as version 2.")).toBeInTheDocument();
    editScript("A line after the fix");
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    expect(await screen.findByText("Saved as version 3.")).toBeInTheDocument();
    expect(mock.put.mock.calls[0]?.[1]).toMatchObject({ body: { base_version: 2 } });
  });

  it("B1-2: shows the server's message when the fix fails", async () => {
    renderReview();
    act(() =>
      mock.emit?.({
        type: "run.fix_failed",
        data: { stage: "fix", message: "The AI could not shorten this line.", retryable: true },
      }),
    );
    expect(
      await screen.findByText(/could not finish: The AI could not shorten this line\./),
    ).toBeInTheDocument();
    expect(screen.getByText(/try Fix with AI again/)).toBeInTheDocument();
  });

  it("B1-7: a reload with a landed fix shows Undo for that version, which restores its base", async () => {
    atVersion(2);
    mock.run.last_fix = { status: "landed", base_version: 1, version: 2, message: "" };
    renderReview();
    expect(screen.getByText("Fixed by AI as version 2.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() =>
      expect(mock.post).toHaveBeenCalledWith(
        "/runs/{run_id}/proposal/restore",
        expect.objectContaining({ body: { base_version: 2, version: 1 } }),
      ),
    );
  });

  it("B1-4: a save after a fix removes the Undo bar", async () => {
    atVersion(2);
    mock.run.last_fix = { status: "landed", base_version: 1, version: 2, message: "" };
    renderReview();
    editScript("My own line");
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    expect(await screen.findByText("Saved as version 3.")).toBeInTheDocument();
    expect(screen.queryByText(/Fixed by AI/)).not.toBeInTheDocument();
  });

  it("F1: never scrolls the window on load or when a new version lands", async () => {
    const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
      configurable: true,
      value: scrollIntoView,
    });
    renderReview();
    editScript("My own line");
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    expect(await screen.findByText("Saved as version 2.")).toBeInTheDocument();
    expect(scrollTo).not.toHaveBeenCalled();
    expect(scrollIntoView).not.toHaveBeenCalled();
    Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
    scrollTo.mockRestore();
  });

  it("F2: the header badge says Fixing… while fixing and Save to render while dirty", () => {
    mock.view.spots = [];
    const { unmount } = renderReview();
    expect(screen.getByText("Ready to render")).toBeInTheDocument();
    editScript("My own line");
    expect(screen.getByText("Save to render")).toBeInTheDocument();
    unmount();
    mock.run.status = "fixing";
    renderReview();
    expect(screen.getByText("Fixing…")).toBeInTheDocument();
    expect(screen.queryByText("Ready to render")).not.toBeInTheDocument();
  });

  it.each([
    ["waiting", "fix", "Waiting for the worker…"],
    ["running", "fix_running", "Rewriting…"],
  ])("U5: the fixing banner says what a %s fix is doing", (phase, stage, text) => {
    mock.view.spots = [];
    mock.run = { ...mock.run, status: "fixing", stage, fix_phase: phase };
    renderReview();
    expect(screen.getByText(new RegExp(`^${text}`))).toHaveAttribute("role", "status");
  });

  it("F3: the Script tab shows measured seconds and flags a block only for a blocking issue", () => {
    const blockId = mock.view.proposal.script.blocks[0]!.block_id;
    mock.view.proposal.checks = [
      {
        name: "length_fit",
        passed: false,
        ref_id: blockId,
        issues: [],
        message: "",
        target: "script_writer",
      },
    ];
    const { unmount } = renderReview();
    fireEvent.click(screen.getByRole("tab", { name: /^Script$/ }));
    expect(screen.queryByText("Flagged")).not.toBeInTheDocument();
    expect(screen.queryByText(/target/)).not.toBeInTheDocument();
    unmount();
    mock.view.proposal.issues = [checkIssue()];
    renderReview();
    fireEvent.click(screen.getByRole("tab", { name: /^Script$/ }));
    expect(screen.getByText("Flagged")).toBeInTheDocument();
  });

  it("B1-5: typing keeps the last checked cards until the debounced check returns", async () => {
    mock.view.preview = {
      voice: "original",
      units: [],
      clips: {},
      failed_blocks: [],
      original_audio_url: "/audio.wav",
    };
    let second: (value: unknown) => void = () => undefined;
    mock.post
      .mockResolvedValueOnce({
        response: { ok: true },
        data: { units: [], issues: [draftIssue("First problem.")] },
      })
      .mockReturnValueOnce(new Promise((resolve) => (second = resolve)));
    renderReview();
    fireEvent.click(screen.getByRole("button", { name: "Shorten the narration" }));
    expect(await screen.findByText("First problem.")).toBeInTheDocument();
    editScript("Typing more");
    fireEvent.click(screen.getByRole("tab", { name: /^Needs you/ }));
    expect(screen.getByText("Checking your edit…")).toBeInTheDocument();
    await waitFor(() => expect(mock.post).toHaveBeenCalledTimes(2));
    expect(screen.getByText("First problem.")).toBeInTheDocument();
    await act(async () =>
      second({
        response: { ok: true },
        data: { units: [], issues: [draftIssue("Second problem.")] },
      }),
    );
    expect(await screen.findByText("Second problem.")).toBeInTheDocument();
    expect(screen.queryByText("First problem.")).not.toBeInTheDocument();
    expect(screen.queryByText("Checking your edit…")).not.toBeInTheDocument();
  });

  it("B1-6: playback never snaps away from a tab the viewer just picked", () => {
    let now = 1_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    const { container } = renderReview();
    fireEvent.click(screen.getByRole("radio", { name: "Full recording" }));
    const video = container.querySelector("video")!;
    const playAt = (time: number) => {
      Object.defineProperty(video, "currentTime", {
        configurable: true,
        writable: true,
        value: time,
      });
      fireEvent.timeUpdate(video);
    };
    const script = () => screen.getByRole("tab", { name: /^Script$/ });
    fireEvent.click(script());
    playAt(43);
    expect(script()).toHaveAttribute("aria-selected", "true");
    now += 4000;
    playAt(44);
    expect(script()).toHaveAttribute("aria-selected", "true");
    playAt(66);
    expect(screen.getByRole("tab", { name: /^Needs you/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });
});
