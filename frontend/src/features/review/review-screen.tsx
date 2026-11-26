"use client";

import { CaretLeft, WarningCircle } from "@phosphor-icons/react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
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
  blockingMessage,
  needsYouSummary,
  refusedSaveMessage,
  renderBlockedReason,
  renderDefaultLines,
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
  blockVoicePending,
  buildReviewTracks,
  clipBlockId,
  playerSegmentsFromEntries,
  voiceBadge,
  type VoiceChoice,
} from "./review-track-model";
import { NeedsYouPanel } from "./needs-you-panel";
import { getPlaybackContext, usePlaybackFollow, type FollowTarget } from "./use-playback-follow";
import { fixBannerText, fixChanges, useFixJob } from "./use-fix-job";

const NO_DISMISSALS = new Set<string>();
const NEWER_VERSION_SAVED = "A newer version was saved (by you, the AI, or another tab).";

/** A text field has focus: playback must not move the panel out from under the typing. */
function typing(): boolean {
  const el = typeof document === "undefined" ? null : document.activeElement;
  return (
    el instanceof HTMLInputElement ||
    el instanceof HTMLTextAreaElement ||
    (el instanceof HTMLElement && el.isContentEditable)
  );
}

/** "AI voice (Coral)", or plain "AI voice" until the voice list loads. */
function voiceLabel(name: string | undefined): string {
  return name ? `AI voice (${name})` : "AI voice";
}

/** Signing a URL again must not reload the same clip; a new content path must. */
function voiceKey(voice: PlayerVoice | undefined): string {
  if (!voice) return "none";
  if (voice.kind === "original") return `original:${voice.url ? "ready" : "none"}`;
  const clips = Object.entries(voice.clips)
    .map(([clipKey, clip]) => `${clipKey}=${clip ? clip.url.split("?")[0] : "-"}`)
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
      const waiting = Object.entries(preview?.clips ?? {}).some(([clipKey, clip]) => {
        const blockId = clipBlockId(clipKey);
        return (
          clip == null &&
          (!failed.has(blockId) ||
            (voiceRetries !== null &&
              voiceRetries.version === query.state.data?.proposal.version &&
              voiceRetries.counts[blockId] !== undefined &&
              (preview?.failure_counts?.[blockId] ?? 0) <= voiceRetries.counts[blockId]!))
        );
      });
      return waiting ? 2000 : false;
    },
  });
  // SSE tells a fix's outcome; this slow poll covers a lost event (publishing is best effort).
  const run = $api.useQuery("get", "/runs/{run_id}", params, {
    refetchInterval: (query) => (query.state.data?.status === "fixing" ? 10_000 : false),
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
  // Suggestions the viewer dismissed, for one proposal version only.
  const [dismissals, setDismissals] = useState<{ version: number; ids: Set<string> } | null>(null);
  const [activeTab, setActiveTab] = useState("needs-you");
  // When the viewer last picked a tab, and the open spot the playhead was last in (see handlePlayerTime).
  const manualTabAt = useRef(0);
  const lastOpenSpot = useRef<string | null>(null);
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
  const playerSrc = video.data?.original_url ?? null;
  const runKey = $api.queryOptions("get", "/runs/{run_id}", params).queryKey;
  const fixJob = useFixJob({
    runId: id,
    runStatus: run.data?.status,
    runStage: run.data?.stage,
    runFixPhase: run.data?.fix_phase,
    lastFix: run.data?.last_fix,
    proposal,
    dirty,
  });
  const fixing = fixJob.fixing;
  // Edits and approval only while the run awaits review and no fix is running or landing.
  const editable = isReviewable(run.data?.status) && !fixing;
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
  // Unsaved edits are previewed with a dry-run plan (no save, no new voice), checked once typing
  // pauses for 400 ms; the last checked cards stay up meanwhile.
  const draftJson = proposal && dirty ? JSON.stringify(toUpdate(proposal, draft)) : null;
  const [checkedJson, setCheckedJson] = useState(draftJson);
  useEffect(() => {
    const timer = setTimeout(() => setCheckedJson(draftJson), 400);
    return () => clearTimeout(timer);
  }, [draftJson]);
  const draftPlan = useQuery({
    queryKey: ["review-draft-plan", id, proposal?.version, checkedJson],
    queryFn: async () => {
      if (!checkedJson) return null;
      const draftBody = JSON.parse(checkedJson) as ReturnType<typeof toUpdate>;
      const r = await fetchClient.POST("/runs/{run_id}/preview", {
        ...params,
        body: {
          script: draftBody.script,
          edit_plan: draftBody.edit_plan,
          seg_contexts: draftBody.seg_contexts ?? [],
        },
      });
      if (!r.data) throw new Error("The edit could not be checked");
      return asSchema("PreviewDraft", r.data);
    },
    enabled: Boolean(dirty && checkedJson && preview),
    placeholderData: keepPreviousData,
    staleTime: Infinity,
    retry: false,
  });
  const checkingDraft =
    dirty &&
    Boolean(preview) &&
    (draftJson !== checkedJson || draftPlan.isFetching || draftPlan.isPlaceholderData);
  const draftCheckFailed = dirty && !checkingDraft && draftPlan.isError;
  const plan = (dirty ? draftPlan.data?.units : null) ?? preview?.units;
  // What will actually render: the fitted units (narration sets the length under AI voice, so a
  // line longer than its picture stretches it). The plan-only estimate is the fallback.
  const renderedDuration = plan
    ? plan.reduce((sum, unit) => sum + unit.seconds, 0)
    : outputDuration;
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
        blockVoicePending(blockId, preview?.clips ?? {}) &&
        (preview?.failure_counts?.[blockId] ?? 0) <= count,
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
  const summary = needsYouSummary({ issues, spots, choices: draft.chosenFixes ?? {} });
  const blocking = summary.blocking;
  // A script block is flagged only while a current blocking problem comes from its failed check.
  const blockingChecks = new Set(
    issues
      .filter((issue) => issue.source === "check" && issue.blocking !== false)
      .map((i) => i.check),
  );
  const flaggedIds = flaggedRefIds(flagged.filter((check) => blockingChecks.has(check.name)));
  const needsYou = summary.blocking + summary.questions;
  const needsYouLabel = fixing
    ? "Fixing…"
    : needsYou > 0
      ? `${summary.blocking} to fix · ${summary.questions} to answer`
      : dirty
        ? "Save to render"
        : "Ready to render";
  const dismissed =
    dismissals && dismissals.version === proposal?.version ? dismissals.ids : NO_DISMISSALS;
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
    seekKey: seekTo,
  });
  const playbackContext = getPlaybackContext(playhead, chapters, followTargets, segments);
  const scriptStartTimes = Object.fromEntries(
    scriptLines.map((line) => [line.block_id, line.start]),
  );
  const fixDiff =
    fixJob.previous && proposal
      ? fixChanges(fixJob.previous, proposal, scriptStartTimes, fixJob.landed?.widened ?? [])
      : [];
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
      // Jump to Needs you only on entering a new open spot, and never right after the viewer
      // picked a tab or while they type.
      const entered = openSpot !== undefined && openSpot.spot_id !== lastOpenSpot.current;
      lastOpenSpot.current = openSpot?.spot_id ?? null;
      if (entered && Date.now() - manualTabAt.current >= 3000 && !typing()) {
        setActiveTab("needs-you");
      }
    },
    [draft.chosenFixes, spots],
  );
  const changeTab = useCallback((tab: string) => {
    manualTabAt.current = Date.now();
    setActiveTab(tab);
  }, []);
  const seek = (time: number) => {
    setPlayhead(time);
    setSeekTo({ time });
  };
  const selectAndSeek = (id: string, time: number, tab?: string) => {
    if (tab) changeTab(tab);
    setSelectedTimelineId(id);
    setPlayhead(time);
    setSeekTo({ time });
  };
  const selectTimelineItem = (id: string) => {
    const target = followTargets.find((item) => item.id === id);
    if (target) changeTab(target.tab);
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

  /** A newer version won: drop the draft and its undo, say so, and load the latest. */
  async function loadLatest(message: string) {
    setDraft(emptyDraft);
    dispatchUndo({ type: "reset" });
    setNotice(message);
    await queryClient.invalidateQueries({ queryKey: proposalKey });
  }

  /** Starts Fix with AI; true when the server accepted the job. */
  async function onFix(issueIds: string[], instruction: string | null): Promise<boolean> {
    setNotice(null);
    setFailures(null);
    const result = await fixJob.start(issueIds, instruction);
    if (result === "version_conflict") await loadLatest(NEWER_VERSION_SAVED);
    else if (result === "not_awaiting_review") {
      setNotice("This run is no longer waiting for review.");
    } else if (result === "failed") {
      setFailures("Fix with AI could not start. Your version is unchanged. Try again.");
    }
    return result === "started";
  }

  async function onUndoFix() {
    const landed = fixJob.landed;
    if (!proposal || !landed) return;
    setNotice(null);
    setFailures(null);
    // Restore the earlier version server-side: a fix changes fields a hand edit may not (ids, estimates).
    const r = await fetchClient
      .POST("/runs/{run_id}/proposal/restore", {
        ...params,
        body: { base_version: proposal.version, version: landed.base_version },
      })
      .catch(() => null);
    const code =
      r?.response.status === 409 ? conflictCode((r.error as { detail?: unknown })?.detail) : null;
    if (r?.data) {
      queryClient.setQueryData(proposalKey, r.data);
      setDraft(emptyDraft);
      dispatchUndo({ type: "reset" });
      setNotice(`Went back. Saved as version ${r.data.proposal.version}.`);
    } else if (code === "version_conflict") {
      await loadLatest(NEWER_VERSION_SAVED);
    } else if (code === "not_awaiting_review") {
      setNotice("This run is no longer waiting for review.");
      await queryClient.invalidateQueries({ queryKey: runKey });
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
      { id: "needs-you", label: "Needs you", count: needsYou },
      { id: "done-by-ai", label: "Done by AI", count: changes.length },
      { id: "script", label: "Script" },
    ],
    value: activeTab,
    onChange: changeTab,
    children: {
      "needs-you": (
        <>
          {editable && dirty && (
            <p className="m-0 mb-2 text-sm text-muted">Save your edits first to use Fix with AI.</p>
          )}
          {checkingDraft && (
            <p role="status" className="m-0 mb-2 text-sm text-muted">
              Checking your edit…
            </p>
          )}
          {draftCheckFailed && (
            <p role="alert" className="m-0 mb-2 text-sm text-danger">
              Could not check this edit. The cards show the saved version; saving still checks it.
            </p>
          )}
          {issues.length > 0 || editable || fixing ? (
            <IssuesPanel
              issues={issues}
              chapters={chapters}
              voice={runVoice}
              canFix={editable && !dirty && !save.isPending && !approve.isPending}
              pending={fixJob.pending}
              onSeek={seek}
              onFix={(issueIds) => void onFix(issueIds, null)}
              onSend={(instruction) => onFix([], instruction)}
              dismissed={dismissed}
              onDismiss={(issueId) => {
                if (!proposal) return;
                const version = proposal.version;
                setDismissals((current) => ({
                  version,
                  ids: new Set([...(current?.version === version ? current.ids : []), issueId]),
                }));
              }}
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
  // Rendering with questions open lets the AI answer them; the dialog says how.
  const defaultLines = renderDefaultLines(spots, draft.chosenFixes ?? {});
  const openQuestions =
    defaultLines.length === 1 ? "1 question is open" : `${defaultLines.length} questions are open`;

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
            {formatClock(duration)} → {formatClock(renderedDuration)}
          </span>
        )}
        <Badge tone={fixing ? "neutral" : needsYou > 0 ? "warning" : dirty ? "neutral" : "success"}>
          {needsYouLabel}
        </Badge>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {(editable || fixing) && (
            <>
              <Button variant="secondary" disabled={!dirty || busy || fixing} onClick={onSave}>
                Save edits
              </Button>
              <Button
                disabled={!proposal || dirty || busy || fixing || blocking > 0}
                onClick={() => setConfirmApprove(true)}
              >
                Render video
              </Button>
            </>
          )}
          <ConfirmDialog
            open={confirmApprove}
            title="Render this version?"
            description={
              defaultLines.length > 0
                ? `${openQuestions}. ${defaultLines.join(". ")}.`
                : "You can still share the original any time."
            }
            confirmLabel={defaultLines.length > 0 ? "Render anyway" : "Render video"}
            cancelLabel={defaultLines.length > 0 ? "Answer them" : "Keep editing"}
            onCancel={() => {
              setConfirmApprove(false);
              if (defaultLines.length > 0) changeTab("needs-you");
            }}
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
        {editable && fixJob.landed && (
          <div className="flex flex-wrap items-center gap-3 rounded-xl bg-sunken px-4 py-2 text-sm">
            <span>Fixed by AI as version {fixJob.landed.version}.</span>
            {fixDiff.length > 0 && (
              <ul
                aria-label="What the fix changed"
                className="m-0 flex list-none flex-wrap gap-2 p-0"
              >
                {fixDiff.map((change) => (
                  <li key={change.id}>
                    <button
                      type="button"
                      className="min-h-11 rounded-lg px-2 text-ink-2 underline hover:text-ink focus-visible:outline-2 focus-visible:outline-accent"
                      onClick={() => seek(change.time)}
                    >
                      {change.label}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <Button variant="secondary" disabled={busy} onClick={() => void onUndoFix()}>
              Undo
            </Button>
          </div>
        )}
        {fixJob.failure && (
          <p
            role="alert"
            className="m-0 rounded-xl border border-danger px-4 py-3 text-sm text-danger"
          >
            {fixJob.failure.message
              ? `Fix with AI could not finish: ${fixJob.failure.message}`
              : "Fix with AI could not finish."}{" "}
            Your version is unchanged. Edit it yourself, or try Fix with AI again.
          </p>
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
            {fixBannerText(fixJob.phase)} The preview keeps playing this version. Editing and
            rendering wait until the fix lands.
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
          {blocking > 0 || flagged.length > 0 ? (
            <section
              role="status"
              className="flex gap-3 rounded-2xl border border-warning/30 bg-warning-soft p-4 text-sm lg:col-span-2"
            >
              <WarningCircle size={20} aria-hidden="true" />
              <p className="m-0 font-medium">
                Check the script and cuts before you render.
                {blocking > 0
                  ? ` ${blocking === 1 ? "1 problem is" : `${blocking} problems are`} listed under Needs you.`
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
            className="min-w-0 rounded-2xl lg:max-h-[calc(100dvh-8rem)] lg:overflow-y-auto border border-line bg-surface p-4 lg:col-start-1 lg:row-start-1"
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
