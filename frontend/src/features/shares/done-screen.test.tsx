import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { segmentsFromChanges, toSourceTime } from "@/lib/cut-map";
import type { components } from "@/api/generated/schema";

const mock = vi.hoisted(() => ({
  run: {
    data: {
      attempt: 1,
      created_at: "2026-10-27T00:00:00Z",
      flags: [],
      id: "run-1",
      mode: "review",
      status: "done",
      video_id: "video-1",
      voice: "ai",
      voice_id: "coral",
    },
  },
  proposal: {
    data: {
      changes: [
        { change_id: "p1", kind: "pause", span: [60, 67], reason: "Pause", undone: false },
        { change_id: "p2", kind: "pause", span: [68, 75], reason: "Pause", undone: false },
        { change_id: "p3", kind: "pause", span: [76, 83], reason: "Pause", undone: false },
        { change_id: "p4", kind: "pause", span: [84, 91], reason: "Pause", undone: false },
        { change_id: "p5", kind: "pause", span: [92, 98], reason: "Pause", undone: false },
        { change_id: "p6", kind: "pause", span: [99, 105], reason: "Pause", undone: false },
        { change_id: "p7", kind: "pause", span: [106, 120], reason: "Pause", undone: true },
        { change_id: "r1", kind: "retake", span: [120, 140], reason: "Retake", undone: false },
        { change_id: "r2", kind: "retake", span: [141, 161], reason: "Retake", undone: false },
        { change_id: "r3", kind: "retake", span: [162, 182], reason: "Retake", undone: false },
        { change_id: "r4", kind: "retake", span: [183, 200], reason: "Retake", undone: true },
        {
          change_id: "s1",
          kind: "speed",
          span: [250, 290],
          speed: 2,
          reason: "Wait",
          undone: false,
        },
        {
          change_id: "s2",
          kind: "speed",
          span: [291, 312],
          speed: 1.5,
          reason: "Wait",
          undone: false,
        },
        {
          change_id: "s3",
          kind: "speed",
          span: [313, 330],
          speed: 2,
          reason: "Wait",
          undone: true,
        },
      ],
      chapters: [{ start: 0, end: 120, title: "Introduction" }],
      spots: [
        { spot_id: "spot-1", span: [20, 21], question: "Keep this?", fixes: [], chosen_by: "user" },
        { spot_id: "spot-2", span: [40, 41], question: "Keep this?", fixes: [], chosen_by: "user" },
        { spot_id: "spot-3", span: [50, 51], question: "Keep this?", fixes: [], chosen_by: "user" },
        {
          spot_id: "spot-4",
          span: [55, 56],
          question: "Keep this?",
          fixes: [],
          chosen_by: "default",
        },
      ],
    },
  },
  voices: { data: { default_voice_id: "coral", voices: [{ id: "coral", label: "Coral" }] } },
  shares: { data: [] as { kind: "cleaned" | "raw"; url: string }[] },
  create: { isPending: false, isError: false, mutate: vi.fn() },
}));

vi.mock("@/api/client", () => ({
  asSchema: (_name: string, data: unknown) => data,
  $api: {
    queryOptions: vi.fn((_method: string, path: string) => ({ queryKey: [path] })),
    useQuery: vi.fn((_method: string, path: string) => {
      if (path === "/runs/{run_id}") return mock.run;
      if (path === "/runs/{run_id}/proposal") return mock.proposal;
      if (path === "/voices") return mock.voices;
      if (path === "/videos/{video_id}/shares") return mock.shares;
      throw new Error(`Unexpected query ${path}`);
    }),
    useMutation: vi.fn(() => mock.create),
  },
}));

vi.mock("@/ui/media-player", () => ({
  MediaPlayer: (props: {
    src: string;
    duration: number;
    mode: string;
    seekTo?: { time: number };
    onTime?: (time: number) => void;
    timeHint?: string;
  }) => (
    <div
      data-testid="done-player"
      data-src={props.src}
      data-duration={props.duration}
      data-mode={props.mode}
      data-seek={props.seekTo?.time ?? "unset"}
      data-hint={props.timeHint ?? "original"}
    >
      <button onClick={() => props.onTime?.(60)}>Move player to one minute</button>
    </div>
  ),
}));

import { DoneScreen } from "./done-screen";

const video = {
  id: "video-1",
  title: "Setting up a new project",
  status: "ready",
  created_at: "2026-10-27T00:00:00Z",
  updated_at: "2026-10-27T00:00:00Z",
  workspace_id: "workspace-1",
  current_run: { run_id: "run-1", status: "done" },
  duration_s: 372,
  playback_url: "/cleaned.mp4",
  original_url: "/original.mp4",
  download_url: "/cleaned-download.mp4",
  original_download_url: "/original-download.mp4",
} as components["schemas"]["Video"];

function renderDoneScreen(
  currentVideo: components["schemas"]["Video"] = video,
  onRefreshVideo = vi.fn(),
) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <DoneScreen video={currentVideo} onRefreshVideo={onRefreshVideo} />
    </QueryClientProvider>,
  );
}

describe("DoneScreen", () => {
  beforeEach(() => {
    mock.shares.data = [];
    mock.create.mutate.mockClear();
  });

  it("shows duration, change counts, narration and spots the user chose", () => {
    renderDoneScreen();

    expect(screen.getByText("2:07")).toBeInTheDocument();
    expect(screen.getByText("6")).toBeInTheDocument();
    expect(screen.getByText("pauses removed")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("retakes removed")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("waits sped up")).toBeInTheDocument();
    expect(
      screen.getByText("Narrated by the AI voice (Coral). 3 spots were your call."),
    ).toBeInTheDocument();
  });

  it("reads the output run, not the current one, and its render units (B2-4)", async () => {
    const { $api } = await import("@/api/client");
    const useQuery = vi.mocked($api.useQuery);
    useQuery.mockClear();
    const original = mock.proposal.data;
    mock.proposal.data = {
      ...original,
      chapters: [{ start: 0, end: 120, title: "Introduction" }],
      preview: {
        voice: "ai",
        units: [
          { audio: "clip", seconds: 50, pieces: [{ src: [0, 50], speed: 1, freeze_s: 0 }] },
          { audio: "clip", seconds: 40, pieces: [{ src: [100, 140], speed: 1, freeze_s: 0 }] },
        ],
      },
    } as typeof original;
    try {
      renderDoneScreen({
        ...video,
        output_run_id: "run-out",
        current_run: { run_id: "run-new", status: "awaiting_review" },
      } as components["schemas"]["Video"]);
    } finally {
      mock.proposal.data = original;
    }

    const runIds = useQuery.mock.calls
      .filter(([, path]) => path === "/runs/{run_id}" || path === "/runs/{run_id}/proposal")
      .map(
        ([, , init]) =>
          (init as unknown as { params: { path: { run_id: string } } }).params.path.run_id,
      );
    expect(new Set(runIds)).toEqual(new Set(["run-out"]));
    expect(screen.getByTestId("done-player")).toHaveAttribute("data-duration", "90");
    expect(screen.getByText("4:42")).toBeInTheDocument();
  });

  it.each([
    [49, "≈", "about the same length"],
    [60, "0:12", "longer"],
    [40, "0:08", "shorter"],
  ])("U7: a %ss cleaned video against a 48s original reads %s %s", (seconds, value, label) => {
    const original = mock.proposal.data;
    mock.proposal.data = {
      ...original,
      preview: {
        voice: "ai",
        units: [{ audio: "clip", seconds, pieces: [{ src: [0, 48], speed: 1, freeze_s: 0 }] }],
      },
    } as typeof original;
    try {
      renderDoneScreen({ ...video, duration_s: 48 } as components["schemas"]["Video"]);
    } finally {
      mock.proposal.data = original;
    }
    const tile = screen.getByText(label).parentElement!;
    expect(tile).toHaveTextContent(value);
    expect(screen.queryByText("0:00")).not.toBeInTheDocument();
  });

  it("creates cleaned and original links with the link-only share contract", () => {
    renderDoneScreen();

    fireEvent.click(screen.getAllByRole("button", { name: "Create link" })[0]);
    fireEvent.click(screen.getAllByRole("button", { name: "Create link" })[1]);

    expect(mock.create.mutate.mock.calls[0][0].body).toEqual({
      kind: "cleaned",
      visibility: "link",
      expires_at: null,
    });
    expect(mock.create.mutate.mock.calls[1][0].body).toEqual({
      kind: "raw",
      visibility: "link",
      expires_at: null,
    });
  });

  it("F6: the player caption follows the selected version", () => {
    renderDoneScreen();
    expect(screen.getByTestId("done-player")).toHaveAttribute("data-hint", "of the cleaned video");
    fireEvent.click(screen.getAllByRole("button", { name: "Play this version" })[1]);
    expect(screen.getByTestId("done-player")).toHaveAttribute("data-hint", "original");
  });

  it("F7: the cleaned summary names only non-zero stats, or the narration when all are zero", () => {
    const full = renderDoneScreen();
    expect(
      screen.getByText("Cleaned version: pauses and retakes are gone, slow parts play faster."),
    ).toBeInTheDocument();
    full.unmount();
    const changes = mock.proposal.data.changes;
    mock.proposal.data.changes = [];
    renderDoneScreen();
    expect(screen.getByText("Narration rewritten; the picture follows it.")).toBeInTheDocument();
    mock.proposal.data.changes = changes;
  });

  it("switches between files at the matching source position", () => {
    renderDoneScreen();
    const player = screen.getByTestId("done-player");
    const changes = mock.proposal.data.changes as components["schemas"]["Change"][];
    const segments = segmentsFromChanges(changes);

    expect(player).toHaveAttribute("data-src", "/cleaned.mp4");
    expect(player).toHaveAttribute("data-mode", "file");
    fireEvent.click(screen.getByRole("button", { name: "Move player to one minute" }));

    fireEvent.click(screen.getAllByRole("button", { name: "Play this version" })[1]);
    expect(screen.getByTestId("done-player")).toHaveAttribute("data-src", "/original.mp4");
    expect(Number(screen.getByTestId("done-player").getAttribute("data-seek"))).toBeCloseTo(
      toSourceTime(60, segments),
    );

    fireEvent.click(screen.getAllByRole("button", { name: "Play this version" })[0]);
    expect(screen.getByTestId("done-player")).toHaveAttribute("data-src", "/cleaned.mp4");
    expect(Number(screen.getByTestId("done-player").getAttribute("data-seek"))).toBeCloseTo(60);
  });

  it("shows a retry action when downloads are unavailable", () => {
    const onRefreshVideo = vi.fn();
    renderDoneScreen({ ...video, download_url: null, original_download_url: null }, onRefreshVideo);

    expect(screen.getByText("Download unavailable.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRefreshVideo).toHaveBeenCalledOnce();
  });

  it("omits the user-choice line when no spots were chosen by the user", () => {
    mock.proposal.data.spots = [
      {
        spot_id: "spot-1",
        span: [20, 21],
        question: "Keep this?",
        fixes: [],
        chosen_by: "default",
      },
    ];

    renderDoneScreen();

    expect(screen.queryByText(/spots? (were|was) your call/)).not.toBeInTheDocument();
  });
});
