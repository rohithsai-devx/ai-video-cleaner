"use client";

import { CaretLeft, WarningCircle } from "@phosphor-icons/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { $api, asSchema, fetchClient } from "@/api/client";
import type { components } from "@/api/generated/schema";
import { fetchWaveformPeaks } from "@/api/waveform";
import { formatClock } from "@/lib/clock";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { Skeleton } from "@/ui/skeleton";
import { Tabs, type TabsProps } from "@/ui/tabs";
import { MediaPlayer, type PlayerVoice } from "@/ui/media-player";
import { Timeline } from "@/ui/timeline";
import { SegmentedControl } from "@/ui/segmented-control";
import { DoneByAiPanel } from "./done-by-ai-panel";
import {
  blockingCount,
  blockingMessage,
  fixOutcome,
  refusedSaveMessage,
  renderBlockedReason,
} from "./issue-model";
import { IssuesPanel } from "./issues-panel";
import {
  conflictCode,
  applyFixToDraft,
  emptyDraft,
  effectiveEntries,
  effectiveTexts,
  failedProposalChecks,
  flaggedRefIds,
  isDirty,
  isReviewable,
  outputLength,
  toUpdate,
  withoutFixesOn,
  type Draft,
  type ProposalDoc,
} from "./review-model";
import { ScriptPanel } from "./script-panel";
import { initialUndoState, undoReducer } from "./undo-model";
import {
  buildReviewTracks,
  playerSegmentsFromEntries,
  voiceBadge,
  type VoiceChoice,
} from "./review-track-model";
import { NeedsYouPanel } from "./needs-you-panel";
import { getPlaybackContext, usePlaybackFollow, type FollowTarget } from "./use-playback-follow";

/** "AI voice (Coral)", or plain "AI voice" until the voice list loads. */
function voiceLabel(name: string | undefined): string {
  return name ? `AI voice (${name})` : "AI voice";
}

/** Signing a URL again must not reload the same clip; a new content path must. */
function voiceKey(voice: PlayerVoice | undefined): string {
  if (!voice) return "none";
  if (voice.kind === "original") return `original:${voice.url ? "ready" : "none"}`;
  const clips = Object.entries(voice.clips)
    .map(([blockId, clip]) => `${blockId}=${clip ? clip.url.split("?")[0] : "-"}`)
    .sort();
  return `ai:${clips.join(",")}`;
}

function useStableVoice(voice: PlayerVoice | undefined): PlayerVoice | undefined {
  const key = voiceKey(voice);
  // Deliberately keyed on the clip identity only: a re-signed URL for the same clip keeps the object.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  return useMemo(() => voice, [key]);
}

export function ReviewScreen({ id }: { id: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const params = { params: { path: { run_id: id } } };
  const [voiceRetries, setVoiceRetries] = useState<{
    version: number;
    counts: Record<string, number>;
  } | null>(null);
  // Poll while voice clips are still being made, so they are picked up as they land.
  const view = $api.useQuery("get", "/runs/{run_id}/proposal", params, {
    refetchInterval: (query) => {
      const preview = query.state.data?.preview;
      const failed = new Set(preview?.failed_blocks ?? []);
      // Failed clips stay null until Retry; polling for them would never end.
      const waiting = Object.entries(preview?.clips ?? {}).some(
        ([blockId, clip]) =>
          clip == null &&
          (!failed.has(blockId) ||
            (voiceRetries !== null &&
              voiceRetries.version === query.state.data?.proposal.version &&
              voiceRetries.counts[blockId] !== undefined &&
              (preview?.failure_counts?.[blockId] ?? 0) <= voiceRetries.counts[blockId]!)),
      );
      return waiting ? 2000 : false;
    },
  });
  const run = $api.useQuery("get", "/runs/{run_id}", params, {
    refetchInterval: (query) => (query.state.data?.status === "fixing" ? 1500 : false),
  });
  const video = $api.useQuery(
    "get",
    "/videos/{video_id}",
    { params: { path: { video_id: run.data?.video_id ?? "" } } },
    { enabled: Boolean(run.data) },
  );
  const waveform = useQuery({
    queryKey: ["review-waveform", id],
    queryFn: ({ signal }) => {
      const url = view.data?.waveform_url;
      if (!url) throw new Error("Waveform URL is unavailable");
      return fetchWaveformPeaks(url, signal);
    },
    enabled: Boolean(view.data?.waveform_url),
    staleTime: Infinity,
    retry: false,
  });
  const voices = $api.useQuery("get", "/voices", {}, { enabled: run.data?.voice === "ai" });
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  const [undoState, dispatchUndo] = useReducer(undoReducer, initialUndoState);
  const [notice, setNotice] = useState<string | null>(null);
  const [failures, setFailures] = useState<string | null>(null);
  // A running Fix with AI (its base version), and the version to go back to after one lands.
  const [fixBase, setFixBase] = useState<{ base: number; previous: ProposalDoc } | null>(null);
  const [undoFix, setUndoFix] = useState<ProposalDoc | null>(null);
  const [activeTab, setActiveTab] = useState("needs-you");
  const [playhead, setPlayhead] = useState(0);
  const [seekTo, setSeekTo] = useState<{ time: number }>();
  const [playerMode, setPlayerMode] = useState<"cleaned-preview" | "file">("cleaned-preview");
  const [voiceChoice, setVoiceChoice] = useState<VoiceChoice>("ai");
  const [selectedTimelineId, setSelectedTimelineId] = useState<string | null>(null);
  const panelRef = useRef<HTMLElement>(null);

  const proposalKey = $api.queryOptions("get", "/runs/{run_id}/proposal", params).queryKey;
  // Plain mutations so the HTTP status is visible (409 and 422 mean different things).
  const save = useMutation({
    mutationFn: async (body: ReturnType<typeof toUpdate>) => {
      const r = await fetchClient.PUT("/runs/{run_id}/proposal", { ...params, body });
      return {
        status: r.response.status,
        data: r.data,
        error: r.error as { detail?: unknown } | undefined,
      };
    },
  });
  const approve = useMutation({
    mutationFn: async (base_version: number) => {
      const r = await fetchClient.POST("/runs/{run_id}/approve", {
        ...params,
        body: { base_version },
      });
      return { status: r.response.status, error: r.error as { detail?: unknown } | undefined };
    },
  });

  const viewData = useMemo(
    () => (view.data ? asSchema("ProposalView", view.data) : undefined),
    [view.data],
  );
  const proposal: ProposalDoc | undefined = viewData?.proposal;
  const changes = viewData?.changes ?? [];
  const dirty = proposal ? isDirty(proposal, draft) : false;
  const entries = proposal ? effectiveEntries(proposal, draft) : [];
  const texts = proposal ? effectiveTexts(proposal, draft) : {};
  const outputDuration = proposal ? outputLength(entries) : 0;
  const duration = video.data?.duration_s ?? outputDuration;
  const flagged = proposal ? failedProposalChecks(proposal) : [];
  const flaggedIds = flaggedRefIds(flagged);
  const playerSrc = video.data?.original_url ?? null;
  const runKey = $api.queryOptions("get", "/runs/{run_id}", params).queryKey;
  // Edits and approval only while the run awaits review; otherwise the screen is read-only.
  const editable = isReviewable(run.data?.status);
  const NEWER_VERSION =
    "Someone else saved a newer version. Your edits were dropped and the latest version is loaded.";
  const narration =
    run.data?.voice === "ai"
      ? voiceLabel(voices.data?.voices.find((voice) => voice.id === run.data?.voice_id)?.label)
      : "my voice";
  const chapters = viewData?.chapters ?? [];
  const spots = useMemo(() => viewData?.spots ?? [], [viewData]);
  const scriptLines = useMemo(() => viewData?.script_lines ?? [], [viewData]);
  const segments = playerSegmentsFromEntries(entries, changes);
  const runVoice = run.data?.voice ?? "original";
  const preview = viewData?.preview ?? null;
  const freshVoice = useMemo((): PlayerVoice | undefined => {
    if (!preview) return undefined;
    // Full recording and "My voice" both play the user's own audio; AI only on the cleaned picture.
    if (playerMode === "cleaned-preview" && preview.voice === "ai" && voiceChoice === "ai") {
      return { kind: "ai", clips: preview.clips ?? {} };
    }
    return { kind: "original", url: preview.original_audio_url ?? null };
  }, [preview, playerMode, voiceChoice]);
  // Each poll re-signs every URL. Keep the same voice object while the clips themselves are unchanged,
  // so the player does not re-seek and re-cue every 2 s.
  const playerVoice = useStableVoice(freshVoice);
  // Unsaved edits are previewed with a dry-run plan (no save, no new voice).
  const draftBody = proposal && dirty ? toUpdate(proposal, draft) : null;
  const draftPlan = useQuery({
    queryKey: ["review-draft-plan", id, draftBody],
    queryFn: async () => {
      if (!draftBody) return null;
      const r = await fetchClient.POST("/runs/{run_id}/preview", {
        ...params,
        body: {
          script: draftBody.script,
          edit_plan: draftBody.edit_plan,
          seg_contexts: draftBody.seg_contexts ?? [],
        },
      });
      return r.data ? asSchema("PreviewDraft", r.data) : null;
    },
    enabled: Boolean(draftBody && preview),
    staleTime: Infinity,
    retry: false,
  });
  const plan = (dirty ? draftPlan.data?.units : null) ?? preview?.units;
  const changedBlocks = proposal
    ? proposal.script.blocks
        .filter(
          (block) => texts[block.block_id] !== undefined && texts[block.block_id] !== block.text,
        )
        .map((block) => block.block_id)
    : [];
  const retryingVoice =
    voiceRetries?.version === proposal?.version &&
    Object.entries(voiceRetries?.counts ?? {}).some(
      ([blockId, count]) =>
        preview?.clips?.[blockId] == null && (preview?.failure_counts?.[blockId] ?? 0) <= count,
    );
  const failedBlocks = (preview?.failed_blocks ?? []).filter(
    (blockId) =>
      !(
        voiceRetries?.version === proposal?.version &&
        voiceRetries?.counts[blockId] !== undefined &&
        (preview?.failure_counts?.[blockId] ?? 0) <= voiceRetries.counts[blockId]!
      ),
  );
  // While the draft is dirty its cards come from the same dry run as its plan, so they show the
  // draft's problems, not the saved version's. Until that run lands, the saved cards stay up.
  const issues = (dirty ? draftPlan.data?.issues : undefined) ?? proposal?.issues ?? [];
  const blocking = blockingCount(issues);
  const fixing = run.data?.status === "fixing" || fixBase !== null;
  const tracks = buildReviewTracks({
    duration,
    voice: runVoice,
    voiceChoice,
    clips: preview?.clips,
    failedBlocks,
    changedBlocks,
    entries,
    changes,
    spots,
    chapters,
    keyframes: view.data?.keyframes ?? [],
    scriptLines,
    waveform: waveform.data ?? null,
  });
  const openSpotCount = spots.filter(
    (spot) => !spot.chosen_fix_id && !draft.chosenFixes?.[spot.spot_id],
  ).length;
  const followTargets: FollowTarget[] = [
    ...spots.map((spot) => ({
      id: `spot-${spot.spot_id}`,
      tab: "needs-you" as const,
      start: spot.span[0],
      end: spot.span[1],
      open: !spot.chosen_fix_id && !draft.chosenFixes?.[spot.spot_id],
    })),
    ...changes.map((change) => ({
      id: `change-${change.change_id}`,
      tab: "done-by-ai" as const,
      start: change.span[0],
      end: change.span[1],
    })),
    ...scriptLines.map((line) => ({
      id: `script-${line.block_id}`,
      tab: "script" as const,
      start: line.start,
      end: line.end,
    })),
  ];
  const activeFollowId = usePlaybackFollow({
    playhead,
    activeTab,
    targets: followTargets,
    panelRef,
  });
  const playbackContext = getPlaybackContext(playhead, chapters, followTargets, segments);
  const scriptStartTimes = Object.fromEntries(
    scriptLines.map((line) => [line.block_id, line.start]),
  );
  const selectedItem = tracks
    .flatMap((track) => track.items)
    .find((item) => item.id === selectedTimelineId);
  const selectedId =
    activeFollowId ??
    (selectedItem && playhead >= selectedItem.start && playhead < selectedItem.end
      ? selectedItem.id
      : null);

  const handlePlayerTime = useCallback(
    (time: number) => {
      setPlayhead(time);
      const openSpot = spots.find(
        (spot) =>
          !spot.chosen_fix_id &&
          !draft.chosenFixes?.[spot.spot_id] &&
          time >= spot.span[0] &&
          time < spot.span[1],
      );
      if (openSpot) setActiveTab("needs-you");
    },
    [draft.chosenFixes, spots],
  );
  const selectAndSeek = (id: string, time: number, tab?: string) => {
    if (tab) setActiveTab(tab);
    setSelectedTimelineId(id);
    setPlayhead(time);
    setSeekTo({ time });
  };
  const selectTimelineItem = (id: string) => {
    const target = followTargets.find((item) => item.id === id);
    if (target) setActiveTab(target.tab);
    setSelectedTimelineId(id);
  };
  const chooseFix = (spot: components["schemas"]["Spot"], fix: components["schemas"]["Fix"]) => {
    if (!proposal) return;
    if (fix.patch.entry) {
      dispatchUndo({ type: "forget", changeId: fix.patch.entry.seg_id });
    }
    setDraft((current) => applyFixToDraft(current, proposal, spot, fix));
  };
  const setChangeUndone = (change: (typeof changes)[number], type: "undo" | "redo") => {
    if (!proposal) return;
    const current =
      draft.entryOverrides?.[change.change_id] ??
      proposal.edit_plan.entries.find((entry) => entry.seg_id === change.change_id);
    if (!current) return;
    const action =
      type === "undo"
        ? ({ type: "undo", change, current } as const)
        : ({ type: "redo", change, current } as const);
    const next = undoReducer(undoState, action);
    dispatchUndo(action);
    setDraft((value) => ({
      ...withoutFixesOn(value, proposal, change.change_id),
      entryOverrides: next.entries,
    }));
  };
  async function onSave() {
    if (!proposal) return;
    setNotice(null);
    setFailures(null);
    const r = await save.mutateAsync(toUpdate(proposal, draft)).catch(() => null);
    if (r?.data) {
      queryClient.setQueryData(proposalKey, r.data);
      setDraft(emptyDraft);
      dispatchUndo({ type: "reset" });
      setNotice(`Saved as version ${r.data.proposal.version}.`);
    } else if (r?.status === 409 && conflictCode(r.error?.detail) === "version_conflict") {
      setDraft(emptyDraft);
      dispatchUndo({ type: "reset" });
      setNotice(NEWER_VERSION);
      await queryClient.invalidateQueries({ queryKey: proposalKey });
    } else if (r?.status === 409 && conflictCode(r.error?.detail) === "not_awaiting_review") {
      // keep the draft; the refreshed run status makes the screen read-only
      setNotice("This run is no longer waiting for review. Your edits were not saved.");
      await queryClient.invalidateQueries({ queryKey: runKey });
    } else {
      setFailures(
        r?.status === 422 ? refusedSaveMessage(r.error?.detail) : "Could not save. Try again.",
      );
    }
  }

  async function onApprove() {
    setNotice(null);
    setFailures(null);
    if (!proposal) return;
    const r = await approve.mutateAsync(proposal.version).catch(() => null);
    const code = r?.status === 409 ? conflictCode(r.error?.detail) : null;
    if (r && r.status === 202) router.push(`/runs/${id}`);
    else if (code === "version_conflict") {
      setDraft(emptyDraft);
      dispatchUndo({ type: "reset" });
      setNotice(NEWER_VERSION);
      await queryClient.invalidateQueries({ queryKey: proposalKey });
    } else if (code === "not_awaiting_review") {
      setNotice("This run is no longer waiting for review.");
      router.push(`/runs/${id}`);
    } else setFailures(r ? blockedText(r.status) : "Could not approve. Try again.");
  }

  /** A refused save or render never shows raw check text: how many problems, and where. */
  function blockedText(status: number): string {
    if (status !== 422) return "Something went wrong. Try again.";
    return blocking > 0
      ? `${blockingMessage(blocking)}. See the cards under Needs you.`
      : "Some problems block this. See the cards under Needs you.";
  }

  async function onFix(issueIds: string[], instruction: string) {
    if (!proposal) return;
    setNotice(null);
    setFailures(null);
    setUndoFix(null);
    const r = await fetchClient
      .POST("/runs/{run_id}/fix", {
        ...params,
        body: {
          base_version: proposal.version,
          issue_ids: issueIds,
          instruction: instruction || null,
        },
      })
      .catch(() => null);
    if (r?.response.status === 202) {
      setFixBase({ base: proposal.version, previous: proposal });
      queryClient.setQueryData(runKey, (current: typeof run.data) =>
        current ? { ...current, status: "fixing" as const } : current,
      );
    } else {
      setFailures("Fix with AI could not start. Your version is unchanged.");
      await queryClient.invalidateQueries({ queryKey: runKey });
    }
  }

  // When the run leaves `fixing`, land on the new version (with Undo) or say it failed.
  const runStatus = run.data?.status;
  useEffect(() => {
    if (!fixBase || runStatus === undefined || runStatus === "fixing") return;
    let cancelled = false;
    void view.refetch().then((result) => {
      if (cancelled) return;
      const version = result.data?.proposal.version;
      const outcome = fixOutcome({ base: fixBase.base, status: runStatus, version });
      setFixBase(null);
      if (outcome === "landed") {
        setDraft(emptyDraft);
        dispatchUndo({ type: "reset" });
        // One message for the landed fix: the Undo bar says what happened (no separate notice).
        setUndoFix(fixBase.previous);
      } else {
        setFailures("Fix with AI could not fix this. Your version is unchanged.");
      }
    });
    return () => {
      cancelled = true;
    };
    // view.refetch is stable enough; re-run only on a status change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fixBase, runStatus]);

  async function onUndoFix() {
    if (!proposal || !undoFix) return;
    setNotice(null);
    setFailures(null);
    // Restore the earlier version server-side: a fix changes fields a hand edit may not (ids, estimates).
    const r = await fetchClient
      .POST("/runs/{run_id}/proposal/restore", {
        ...params,
        body: { base_version: proposal.version, version: undoFix.version },
      })
      .catch(() => null);
    if (r?.data) {
      queryClient.setQueryData(proposalKey, r.data);
      setUndoFix(null);
      setNotice(`Went back. Saved as version ${r.data.proposal.version}.`);
    } else {
      setFailures("Could not undo the fix. Try again.");
    }
  }

  async function retryVoice() {
    if (!proposal || retryingVoice) return;
    const retry = {
      version: proposal.version,
      counts: Object.fromEntries(
        failedBlocks.map((blockId) => [blockId, preview?.failure_counts?.[blockId] ?? 0]),
      ),
    };
    const r = await fetchClient
      .POST("/runs/{run_id}/voice/retry", { ...params, body: { block_ids: failedBlocks } })
      .catch(() => null);
    if (r && r.response.ok) {
      setVoiceRetries(retry);
      await queryClient.invalidateQueries({ queryKey: proposalKey });
    } else setFailures("Could not retry the voice. Try again.");
  }

  const tabs: TabsProps = {
    label: "Review sections",
    tabs: [
      { id: "needs-you", label: "Needs you", count: openSpotCount + issues.length },
      { id: "done-by-ai", label: "Done by AI", count: changes.length },
      { id: "script", label: "Script" },
    ],
    value: activeTab,
    onChange: setActiveTab,
    children: {
      "needs-you": (
        <>
          {editable && dirty && (
            <p className="m-0 mb-2 text-sm text-muted">Save your edits first to use Fix with AI.</p>
          )}
          {issues.length > 0 || editable || fixing ? (
            <IssuesPanel
              issues={issues}
              chapters={chapters}
              voice={runVoice}
              canFix={editable && !dirty && !save.isPending && !approve.isPending && !fixing}
              onSeek={(time) => {
                setPlayhead(time);
                setSeekTo({ time });
              }}
              onFix={(issueIds, instruction) => void onFix(issueIds, instruction)}
            />
          ) : null}
          {spots.length > 0 || issues.length === 0 ? (
            <NeedsYouPanel
              spots={spots}
              chapters={chapters}
              chosenFixes={draft.chosenFixes ?? {}}
              editable={editable}
              playhead={playhead}
              onChooseFix={chooseFix}
              activeId={activeFollowId}
              onSelect={(spotId, start) => selectAndSeek(`spot-${spotId}`, start, "needs-you")}
            />
          ) : null}
        </>
      ),
      "done-by-ai": (
        <DoneByAiPanel
          changes={changes}
          entries={entries}
          editable={editable}
          onUndo={(change) => setChangeUndone(change, "undo")}
          onRedo={(change) => setChangeUndone(change, "redo")}
          activeId={activeFollowId}
          onSelect={(changeId, start) => selectAndSeek(`change-${changeId}`, start, "done-by-ai")}
        />
      ),
      script: (
        <ScriptPanel
          blocks={proposal?.script.blocks ?? []}
          draftTexts={texts}
          flaggedIds={flaggedIds}
          editable={editable}
          activeId={activeFollowId}
          startTimes={scriptStartTimes}
          onSelect={(blockId, start) => selectAndSeek(`script-${blockId}`, start, "script")}
          onTextChange={(blockId, text) =>
            setDraft((current) => ({
              ...current,
              texts: { ...current.texts, [blockId]: text },
            }))
          }
        />
      ),
    },
  };

  const busy = save.isPending || approve.isPending;
  // The render button explains itself with one line; only the first reason in the order shows.
  const renderReason = renderBlockedReason({
    saving: save.isPending,
    rendering: approve.isPending,
    fixing,
    dirty,
    blocking,
  });
  const [confirmApprove, setConfirmApprove] = useState(false);

  return (
    <div className="min-h-screen bg-canvas text-ink">
      <header className="flex min-h-16 flex-wrap items-center gap-x-4 gap-y-3 border-b border-line bg-surface px-4 py-3 sm:px-8">
        <Link
          href={`/runs/${id}`}
          className="inline-flex min-h-11 items-center gap-2 text-sm text-muted no-underline hover:text-ink"
        >
          <CaretLeft size={16} aria-hidden="true" />
          Back
        </Link>
        <span aria-hidden="true" className="text-line-strong">
          /
        </span>
        <span className="min-w-0 flex-1 truncate text-sm font-medium">
          {video.data?.title ?? "Review"}
        </span>
        {proposal && <span className="text-xs text-muted">Version {proposal.version}</span>}
        <span className="text-sm text-muted">Narration: {narration}</span>
        <SegmentedControl
          name="review-preview"
          legend="Preview version"
          options={[
            { value: "cleaned-preview", label: "Cleaned" },
            { value: "file", label: "Full recording" },
          ]}
          value={playerMode}
          onChange={(value) => setPlayerMode(value === "file" ? "file" : "cleaned-preview")}
          size="sm"
        />
        {proposal && (
          <span className="font-mono text-sm tabular-nums text-ink-2">
            {formatClock(duration)} → {formatClock(outputDuration)}
          </span>
        )}
        <Badge tone={openSpotCount + issues.length > 0 ? "warning" : "success"}>
          {openSpotCount + issues.length === 0
            ? "All decided"
            : openSpotCount + issues.length === 1
              ? "1 needs you"
              : `${openSpotCount + issues.length} need you`}
        </Badge>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {editable && (
            <>
              <Button variant="secondary" disabled={!dirty || busy} onClick={onSave}>
                Save edits
              </Button>
              <Button
                disabled={!proposal || dirty || busy || blocking > 0}
                onClick={() => setConfirmApprove(true)}
              >
                Render video
              </Button>
            </>
          )}
          <ConfirmDialog
            open={confirmApprove}
            title="Render this version?"
            description="You can still share the original any time."
            confirmLabel="Render video"
            cancelLabel="Keep editing"
            onCancel={() => setConfirmApprove(false)}
            onConfirm={() => {
              setConfirmApprove(false);
              void onApprove();
            }}
          />
        </div>
      </header>

      <div
        aria-live="polite"
        className="mx-auto flex max-w-[1600px] flex-col gap-2 px-3 pt-3 sm:px-6"
      >
        {notice && <p className="m-0 rounded-xl bg-sunken px-4 py-3 text-sm">{notice}</p>}
        {undoFix && (
          <div className="flex flex-wrap items-center gap-3 rounded-xl bg-sunken px-4 py-2 text-sm">
            <span>Fixed by AI as version {proposal?.version}.</span>
            <Button variant="secondary" disabled={busy || fixing} onClick={() => void onUndoFix()}>
              Undo
            </Button>
          </div>
        )}
        {failures && (
          <p
            role="alert"
            className="m-0 rounded-xl border border-danger px-4 py-3 text-sm text-danger"
          >
            {failures}
          </p>
        )}
        {editable && renderReason && <p className="m-0 text-sm text-muted">{renderReason}</p>}
        {fixing && (
          <p role="status" className="m-0 rounded-xl bg-accent-soft px-4 py-3 text-sm font-medium">
            Fixing… The preview keeps playing this version. Editing and rendering wait until the fix
            lands.
          </p>
        )}
        {run.data && !editable && !fixing && (
          <p className="m-0 rounded-xl bg-sunken px-4 py-3 text-sm">
            This proposal can no longer be edited.
          </p>
        )}
        {proposal?.flags.includes("spot_generation_failed") && (
          <p role="status" className="m-0 rounded-xl bg-warning-soft px-4 py-3 text-sm">
            The AI could not prepare review questions. Review the script and cuts before rendering.
          </p>
        )}
      </div>

      {view.isError ? (
        <p role="alert" className="m-4 text-sm text-danger">
          Could not load this proposal.
        </p>
      ) : !proposal ? (
        <Skeleton className="mx-3 mt-3 h-64 w-auto sm:mx-6" />
      ) : (
        <main className="mx-auto grid max-w-[1600px] grid-cols-1 gap-3 px-3 py-3 sm:px-6 lg:grid-cols-[minmax(340px,420px)_minmax(560px,1fr)]">
          {issues.length > 0 || flagged.length > 0 || proposal.flags.length > 0 ? (
            <section
              role="status"
              className="flex gap-3 rounded-2xl border border-warning/30 bg-warning-soft p-4 text-sm lg:col-span-2"
            >
              <WarningCircle size={20} aria-hidden="true" />
              <p className="m-0 font-medium">
                Check the script and cuts before you render.
                {issues.length > 0
                  ? ` ${issues.length === 1 ? "1 problem is" : `${issues.length} problems are`} listed under Needs you.`
                  : ""}
              </p>
            </section>
          ) : null}

          <section className="rounded-2xl border border-line bg-surface p-3 lg:col-start-2 lg:row-start-1 lg:p-4">
            {playerSrc ? (
              <MediaPlayer
                src={playerSrc}
                duration={duration}
                mode={playerMode}
                segments={segments}
                chapters={chapters}
                badge={voiceBadge(playerMode, runVoice, voiceChoice)}
                voice={playerVoice}
                plan={plan}
                onTime={handlePlayerTime}
                seekTo={seekTo}
              />
            ) : (
              <div className="flex aspect-video w-full items-center justify-center rounded-xl bg-player text-sm text-white">
                Preview not available yet
              </div>
            )}
          </section>

          <section
            ref={panelRef}
            className="min-w-0 rounded-2xl border border-line bg-surface p-4 lg:col-start-1 lg:row-start-1"
          >
            <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg bg-sunken px-3 py-2 text-sm">
              <span className="font-medium">Now</span>
              <span className="font-mono tabular-nums">{formatClock(playhead)}</span>
              <span aria-hidden="true" className="text-muted">
                ·
              </span>
              <span className="min-w-0 flex-1 truncate">{playbackContext.chapter}</span>
              <Badge tone={playbackContext.state === "Needs you" ? "warning" : "neutral"}>
                {playbackContext.state}
              </Badge>
            </div>
            <Tabs {...tabs} />
          </section>

          <section className="lg:col-span-2">
            {runVoice === "ai" ? (
              <div className="mb-2 flex items-center gap-2">
                <SegmentedControl
                  name="review-voice"
                  legend="Voice"
                  options={[
                    { value: "ai", label: "AI voice" },
                    { value: "mine", label: "My voice" },
                  ]}
                  value={voiceChoice}
                  onChange={(value) => setVoiceChoice(value === "mine" ? "mine" : "ai")}
                  size="sm"
                />
                {failedBlocks.length > 0 ? (
                  <span className="flex items-center gap-2 text-sm">
                    Voice failed
                    <Button
                      variant="secondary"
                      disabled={retryingVoice}
                      onClick={() => void retryVoice()}
                    >
                      Retry
                    </Button>
                  </span>
                ) : null}
                {changedBlocks.length > 0 ? (
                  <span className="text-sm text-muted">Save to hear the new line.</span>
                ) : null}
              </div>
            ) : null}
            <Timeline
              duration={duration}
              playhead={playhead}
              tracks={tracks}
              selectedId={selectedId}
              onSeek={(time) => {
                setPlayhead(time);
                setSeekTo({ time });
              }}
              onSelect={selectTimelineItem}
            />
            <ul className="m-0 mt-3 flex list-none flex-wrap gap-4 p-0 text-xs text-muted">
              <li className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="inline-block h-3 w-3 rounded-sm border border-dashed border-line-strong bg-sunken"
                />
                Removed
              </li>
              <li className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="inline-flex h-5 min-w-7 items-center justify-center rounded bg-accent-soft px-1 font-mono text-[10px] text-ink"
                >
                  2×
                </span>
                Sped up
              </li>
              <li className="flex items-center gap-2">
                <span aria-hidden="true" className="inline-block size-3 rounded-sm bg-flag" />
                Needs you
              </li>
              <li className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="inline-block size-3 rounded-sm border-2 border-ink"
                />
                Selected
              </li>
            </ul>
            <p className="m-0 mt-3 text-xs text-muted">
              {playerMode === "file"
                ? "Original: plays everything, removed parts are shaded."
                : "Cleaned: plays the video as it will render."}{" "}
              Click anything on the timeline to jump there.
            </p>
          </section>
        </main>
      )}
    </div>
  );
}
