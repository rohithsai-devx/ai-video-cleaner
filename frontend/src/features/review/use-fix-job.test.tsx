import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import demo from "../../../e2e/fixtures/proposal-demo.json";
import type { ProposalDoc } from "./review-model";

const post = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({
  fetchClient: { POST: post },
  $api: { queryOptions: (_method: string, path: string) => ({ queryKey: [path] }) },
}));
vi.mock("@/api/events", () => ({ openRunEvents: () => () => undefined }));

import { fixBannerText, fixChanges, fixPhaseOf, useFixJob } from "./use-fix-job";

const proposal = structuredClone(demo.proposal) as unknown as ProposalDoc;

describe("useFixJob", () => {
  it("B1-3: a double click sends one POST", async () => {
    let accept: (value: unknown) => void = () => undefined;
    post.mockReturnValue(new Promise((resolve) => (accept = resolve)));
    const client = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(
      () =>
        useFixJob({
          runId: "run-1",
          runStatus: "awaiting_review",
          lastFix: null,
          proposal,
          dirty: false,
        }),
      { wrapper },
    );
    let first: Promise<string> = Promise.resolve("");
    let second: Promise<string> = Promise.resolve("");
    act(() => {
      first = result.current.start(["issue-1"], null);
      second = result.current.start(["issue-1"], null);
    });
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    await act(async () => accept({ response: { status: 202 } }));
    expect(await first).toBe("started");
    expect(await second).toBe("busy");
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("lists the cuts and reworded lines a fix made", () => {
    const after = structuredClone(proposal);
    after.edit_plan.entries[1] = { ...after.edit_plan.entries[1]!, action: "keep" };
    after.edit_plan.entries[0] = { ...after.edit_plan.entries[0]!, action: "cut" };
    after.script.blocks[0] = { ...after.script.blocks[0]!, text: "Reworded." };
    const lines = fixChanges(proposal, after, { [after.script.blocks[0]!.block_id]: 5 });
    expect(lines.map((line) => line.label)).toEqual([
      "Cut 0:00–0:10",
      "Kept 0:10–0:30",
      "Reworded the line at 0:05",
    ]);
  });

  it("U3: names a line the fix widened to, beyond the cards it was asked about", () => {
    const after = structuredClone(proposal);
    const [first, second] = after.script.blocks;
    after.script.blocks[0] = { ...first!, text: "Asked about." };
    after.script.blocks[1] = { ...second!, text: "Widened to." };
    const starts = { [first!.block_id]: 0, [second!.block_id]: 26 };
    expect(fixChanges(proposal, after, starts, [second!.block_id]).map((l) => l.label)).toEqual([
      "Reworded the line at 0:00",
      "Also reworded the line at 0:26 to pass a check",
    ]);
  });

  it.each([
    ["waiting", "fix", "waiting", "Waiting for the worker…"],
    ["running", "fix_running", "running", "Rewriting…"],
    [null, "fix_running", "running", "Rewriting…"], // an SSE stage update without fix_phase
    [null, null, "waiting", "Waiting for the worker…"],
  ] as const)("U5: fix_phase %s with stage %s is %s", (fixPhase, stage, phase, banner) => {
    const client = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(
      () =>
        useFixJob({
          runId: "run-1",
          runStatus: "fixing",
          runStage: stage,
          runFixPhase: fixPhase,
          lastFix: null,
          proposal,
          dirty: false,
        }),
      { wrapper },
    );
    expect(result.current.fixing).toBe(true);
    expect(result.current.phase).toBe(phase);
    expect(fixBannerText(result.current.phase)).toBe(banner);
    expect(fixPhaseOf({ fix_phase: fixPhase, stage })).toBe(phase);
  });

  it("F4: leaves out a kept span shorter than 0.1 s", () => {
    const before = structuredClone(proposal);
    before.edit_plan.entries[1] = { ...before.edit_plan.entries[1]!, src: [15, 15.05] };
    const after = structuredClone(before);
    after.edit_plan.entries[1] = { ...after.edit_plan.entries[1]!, action: "keep" };
    expect(fixChanges(before, after, {}).map((line) => line.label)).not.toContain("Kept 0:15–0:15");
  });
});
