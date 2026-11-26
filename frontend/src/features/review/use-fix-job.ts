"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { $api, fetchClient } from "@/api/client";
import { openRunEvents, type RunEvent } from "@/api/events";
import type { components } from "@/api/generated/schema";
import { formatClock } from "@/lib/clock";
import { conflictCode, type ProposalDoc } from "./review-model";

type Run = components["schemas"]["Run"];
export type FixOutcome = components["schemas"]["LastFix"];
export type FixStartResult =
  "started" | "busy" | "version_conflict" | "not_awaiting_review" | "failed";
export type FixChange = { id: string; label: string; time: number };
/** Where a fix in flight is: queued for the worker, or being rewritten. */
export type FixPhase = "waiting" | "running";

/** The run's fix phase; the stage covers an SSE status event that carries no fix_phase. */
export function fixPhaseOf(run: Pick<Run, "fix_phase" | "stage"> | undefined): FixPhase {
  return run?.fix_phase === "running" || run?.stage === "fix_running" ? "running" : "waiting";
}

/** The fixing banner's lead: what the fix is doing now. */
export function fixBannerText(phase: FixPhase): string {
  return phase === "running" ? "Rewriting…" : "Waiting for the worker…";
}

function keys(runId: string) {
  const params = { params: { path: { run_id: runId } } };
  return {
    run: $api.queryOptions("get", "/runs/{run_id}", params).queryKey,
    proposal: $api.queryOptions("get", "/runs/{run_id}/proposal", params).queryKey,
  };
}

/**
 * One Fix with AI, start to outcome. The server owns the outcome: it arrives on the run's SSE stream
 * as `run.proposal_ready` or `run.fix_failed`, as the run leaving `fixing`, or after a reload as the
 * run's `last_fix`. The screen stays read-only (`fixing`) until the proposal refetch
 * that follows lands, so nothing is edited on a version that is about to be replaced.
 */
export function useFixJob({
  runId,
  runStatus,
  runStage,
  runFixPhase,
  lastFix,
  proposal,
  dirty,
}: {
  runId: string;
  runStatus: Run["status"] | undefined;
  runStage?: Run["stage"];
  runFixPhase?: Run["fix_phase"];
  lastFix: FixOutcome | null | undefined;
  proposal: ProposalDoc | undefined;
  dirty: boolean;
}) {
  const queryClient = useQueryClient();
  // The outcome told by an event in this session; `last_fix` covers a reload.
  const [local, setLocal] = useState<FixOutcome | null>(null);
  // The version a fix started from, kept to list what the fix changed.
  const [previous, setPrevious] = useState<ProposalDoc | null>(null);
  // Refetches still in flight after a fix ended; read-only until they land.
  const [settling, setSettling] = useState(0);
  const inFlight = useRef(false);

  const mutation = useMutation({
    mutationFn: async (body: {
      base_version: number;
      issue_ids: string[];
      instruction: string | null;
    }) => {
      const r = await fetchClient.POST("/runs/{run_id}/fix", {
        params: { path: { run_id: runId } },
        body,
      });
      return { status: r.response.status, error: r.error as { detail?: unknown } | undefined };
    },
  });

  const settle = useCallback(() => {
    const { run, proposal } = keys(runId);
    setSettling((n) => n + 1);
    void Promise.all([
      queryClient.invalidateQueries({ queryKey: proposal }),
      queryClient.invalidateQueries({ queryKey: run }),
    ]).finally(() => setSettling((n) => n - 1));
  }, [queryClient, runId]);

  const prevStatus = useRef(runStatus);
  useEffect(() => {
    const prev = prevStatus.current;
    prevStatus.current = runStatus;
    if (prev === "fixing" && runStatus !== undefined && runStatus !== "fixing") settle();
  }, [runStatus, settle]);

  function onEvent(event: RunEvent) {
    if (event.type === "run.fix_failed") {
      // A failed fix leaves the shown version as it was: that is its base.
      const base = proposal?.version ?? previous?.version;
      if (base !== undefined) {
        setLocal({
          status: "failed",
          base_version: base,
          message: event.data.message,
          widened: [],
        });
      }
      settle();
    } else if (event.type === "run.proposal_ready") {
      // Without a known base (a remount mid-fix) the refetched run's last_fix tells the outcome.
      if (previous && event.data.version === previous.version + 1) {
        setLocal({
          status: "landed",
          base_version: previous.version,
          version: event.data.version,
          message: "",
          widened: [], // the refetched run's last_fix names them
        });
      }
      settle();
    }
  }

  const onEventRef = useRef(onEvent);
  useEffect(() => {
    onEventRef.current = onEvent;
  });
  // Review only needs the stream while the run is in review (features/runs is not importable here).
  const live = runStatus === "awaiting_review" || runStatus === "fixing";
  useEffect(() => {
    if (!live) return;
    const { run } = keys(runId);
    return openRunEvents(runId, {
      onEvent: (event) => {
        if (event.type === "run.status") {
          queryClient.setQueryData(run, (current: Run | undefined) =>
            current
              ? {
                  ...current,
                  status: event.data.status,
                  stage: event.data.stage ?? null,
                  fix_phase:
                    event.data.status === "fixing"
                      ? fixPhaseOf({ fix_phase: null, stage: event.data.stage ?? null })
                      : null,
                }
              : current,
          );
        }
        onEventRef.current(event);
      },
      // Events can be missed while disconnected; the REST snapshot (polled while fixing) is the truth.
      onError: () => void queryClient.invalidateQueries({ queryKey: run }),
    });
  }, [live, runId, queryClient]);

  async function start(issueIds: string[], instruction: string | null): Promise<FixStartResult> {
    if (!proposal || inFlight.current) return "busy";
    inFlight.current = true;
    try {
      const r = await mutation
        .mutateAsync({
          base_version: proposal.version,
          issue_ids: issueIds,
          instruction: instruction || null,
        })
        .catch(() => null);
      if (r?.status === 202) {
        setLocal(null);
        setPrevious(proposal);
        const { run } = keys(runId);
        // A poll already in flight must not overwrite the optimistic status with the old one.
        await queryClient.cancelQueries({ queryKey: run });
        queryClient.setQueryData(run, (current: Run | undefined) =>
          current
            ? { ...current, status: "fixing" as const, fix_phase: "waiting" as const }
            : current,
        );
        return "started";
      }
      const code = r?.status === 409 ? conflictCode(r.error?.detail) : null;
      if (code === "not_awaiting_review") {
        await queryClient.invalidateQueries({ queryKey: keys(runId).run });
        return "not_awaiting_review";
      }
      return code === "version_conflict" ? "version_conflict" : "failed";
    } finally {
      inFlight.current = false;
    }
  }

  const fixing = runStatus === "fixing" || mutation.isPending || settling > 0;
  // Pending: not queued yet. Fixing: the run says. Settling: the fix ended and its result loads.
  const phase: FixPhase =
    runStatus === "fixing"
      ? fixPhaseOf({ fix_phase: runFixPhase ?? null, stage: runStage ?? null })
      : mutation.isPending
        ? "waiting"
        : "running";
  const version = proposal?.version;
  const shown = (o: FixOutcome | null | undefined) =>
    o != null &&
    version !== undefined &&
    (o.status === "landed" ? o.version === version : o.base_version === version);
  // The server's last_fix tells the same landed outcome as this session's event, plus the widened
  // lines, once the run refetch arrives.
  const sameLanding =
    local?.status === "landed" && lastFix?.status === "landed" && lastFix.version === local.version;
  const outcome = fixing ? null : ([sameLanding ? lastFix : local, lastFix].find(shown) ?? null);
  const landed = outcome?.status === "landed" && !dirty ? outcome : null;

  return {
    start,
    fixing,
    /** While fixing: "waiting" until the worker picks the fix up, then "running". */
    phase,
    pending: mutation.isPending,
    /** A failed or dropped fix on the version shown, with the server's message. */
    failure: outcome && outcome.status !== "landed" ? outcome : null,
    /** A fix that landed on the version shown, while it can still be undone. */
    landed,
    /** The version the landed fix started from, when this session started it. */
    previous: landed && previous?.version === landed.base_version ? previous : null,
  };
}

function cutKey(src: [number, number] | number[]): string {
  return `${src[0]}-${src[1]}`;
}

/**
 * What a fix changed, from `before` to `after`: cuts added or removed and lines reworded. A line in
 * `widened` is one the fix was not asked about but reworded because a check failed there.
 */
export function fixChanges(
  before: ProposalDoc,
  after: ProposalDoc,
  lineStarts: Record<string, number>,
  widened: readonly string[] = [],
): FixChange[] {
  const cuts = (p: ProposalDoc) =>
    new Map(
      p.edit_plan.entries
        .filter((entry) => entry.action === "cut")
        .map((entry) => [cutKey(entry.src), entry.src] as const),
    );
  const was = cuts(before);
  const now = cuts(after);
  const span = (src: readonly number[]) => `${formatClock(src[0]!)}–${formatClock(src[1]!)}`;
  const oldText = new Map(before.script.blocks.map((block) => [block.block_id, block.text]));
  return [
    ...[...now]
      .filter(([key]) => !was.has(key))
      .map(([key, src]) => ({ id: `cut-${key}`, label: `Cut ${span(src)}`, time: src[0]! })),
    ...[...was]
      // A zero-length span ("Kept 0:15–0:15") is not a change anyone can see.
      .filter(([key, src]) => !now.has(key) && src[1]! - src[0]! >= 0.1)
      .map(([key, src]) => ({ id: `kept-${key}`, label: `Kept ${span(src)}`, time: src[0]! })),
    ...after.script.blocks
      .filter((block) => oldText.get(block.block_id) !== block.text)
      .map((block) => {
        const time = lineStarts[block.block_id] ?? 0;
        return {
          id: `line-${block.block_id}`,
          label: widened.includes(block.block_id)
            ? `Also reworded the line at ${formatClock(time)} to pass a check`
            : `Reworded the line at ${formatClock(time)}`,
          time,
        };
      }),
  ];
}
