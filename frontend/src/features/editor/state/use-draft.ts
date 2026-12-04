"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { asSchema, fetchClient } from "@/api/client";
import type {
  Conflict,
  Created,
  DraftView,
  EditDocView,
  MediaView,
  Op,
  PlaybackPlan,
  StaleRev,
  VersionListItem,
  VersionView,
  WriteIssues,
} from "@/api/types";
import { capitalize, describeItem, joinNames } from "../issues/describe";
import { nextNoticeId, setUiState } from "../issues/ui-state";
import { useEditor } from "./editor-store";

// Keys use openapi-react-query's shape, so `$api.useQuery` elsewhere shares these cache entries.
export function draftKey(videoId: string) {
  return ["get", "/videos/{video_id}/draft", { params: { path: { video_id: videoId } } }] as const;
}

export function versionsKey(videoId: string) {
  return [
    "get",
    "/videos/{video_id}/versions",
    { params: { path: { video_id: videoId } } },
  ] as const;
}

export function versionKey(versionId: string) {
  return [
    "get",
    "/versions/{version_id}",
    { params: { path: { version_id: versionId } } },
  ] as const;
}

export function errorMessage(error: unknown, fallback: string): string {
  if (
    error &&
    typeof error === "object" &&
    "message" in error &&
    typeof error.message === "string"
  ) {
    return error.message;
  }
  return fallback;
}

export async function fetchDraft(videoId: string): Promise<DraftView> {
  const res = await fetchClient.GET("/videos/{video_id}/draft", {
    params: { path: { video_id: videoId } },
  });
  if (!res.data) throw new Error(errorMessage(res.error, "The draft is not available."));
  return asSchema("DraftView", res.data);
}

export function useDraft() {
  const { videoId } = useEditor();
  return useQuery({ queryKey: draftKey(videoId), queryFn: () => fetchDraft(videoId) });
}

export function useVersions() {
  const { videoId } = useEditor();
  return useQuery({
    queryKey: versionsKey(videoId),
    queryFn: async (): Promise<VersionListItem[]> => {
      const res = await fetchClient.GET("/videos/{video_id}/versions", {
        params: { path: { video_id: videoId } },
      });
      if (!res.data) throw new Error(errorMessage(res.error, "Versions are not available."));
      return res.data;
    },
  });
}

export function useVersion(versionId: string | null) {
  return useQuery({
    queryKey: versionKey(versionId ?? ""),
    queryFn: async (): Promise<VersionView> => {
      const res = await fetchClient.GET("/versions/{version_id}", {
        params: { path: { version_id: versionId ?? "" } },
      });
      if (!res.data) throw new Error(errorMessage(res.error, "That version is not available."));
      return asSchema("VersionView", res.data);
    },
    enabled: versionId !== null,
    staleTime: Infinity, // versions are immutable
  });
}

/** What the editor shows: the draft (editable) or an opened version (read-only). */
export type EditorDoc = {
  doc: EditDocView;
  plan: PlaybackPlan;
  media: MediaView | null;
  readOnly: boolean;
  draft: DraftView | null;
  version: VersionView | null;
};

export function useEditorDoc(): { data: EditorDoc | null; isPending: boolean; isError: boolean } {
  const { view } = useEditor();
  const draft = useDraft();
  const version = useVersion(view.kind === "version" ? view.versionId : null);
  if (view.kind === "version") {
    const v = version.data;
    return {
      data: v
        ? {
            doc: v.doc,
            plan: v.playback,
            media: draft.data?.media ?? null,
            readOnly: true,
            draft: draft.data ?? null,
            version: v,
          }
        : null,
      isPending: version.isPending,
      isError: version.isError,
    };
  }
  const d = draft.data;
  return {
    data: d
      ? { doc: d.doc, plan: d.playback, media: d.media, readOnly: false, draft: d, version: null }
      : null,
    isPending: draft.isPending,
    isError: draft.isError,
  };
}

export type ApplyOptions = {
  /** Validate and apply in memory only: the result says what would change; nothing is written. */
  dryRun?: boolean;
};

export type ApplyResult =
  | { ok: true; dryRun: boolean; changed: string[]; created: Created[]; issues: WriteIssues }
  | { ok: false; message: string; conflicts?: Conflict[] };

/** A 409 body from a draft write, undo, redo or save that named an old rev. */
export function isStaleRev(error: unknown): error is StaleRev {
  return (
    Boolean(error) &&
    typeof error === "object" &&
    (error as { code?: unknown }).code === "stale_rev" &&
    "draft" in (error as object)
  );
}

/**
 * Applies ops to the draft as one undo step and writes the result (rev, doc, plan, issues) into the
 * draft cache. On 409 stale_rev the cache takes the server's draft; when no conflicting items are
 * named the same ops are re-sent once on the new rev, otherwise nothing is re-sent and a conflict
 * notice asks the user to apply theirs on top or keep the newer edit (design §11). A dry run sends
 * `dry_run: true` and leaves the cache, flashes and notices alone. Failures are toasted.
 */
export function useApplyOps() {
  const { videoId, notify, flash, view } = useEditor();
  const qc = useQueryClient();

  const send = useCallback(
    async (ops: Op[], dryRun: boolean): Promise<ApplyResult> => {
      const key = draftKey(videoId);
      const cached = qc.getQueryData<DraftView>(key);
      const before: DraftView =
        cached ?? (await qc.fetchQuery({ queryKey: key, queryFn: () => fetchDraft(videoId) }));
      let rev = before.rev;
      for (let attempt = 0; attempt < 2; attempt++) {
        const res = await fetchClient.PATCH("/videos/{video_id}/draft", {
          params: { path: { video_id: videoId } },
          body: { base_rev: rev, ops, dry_run: dryRun },
        });
        if (res.data) {
          const patched = asSchema("DraftPatched", res.data);
          const result: ApplyResult = {
            ok: true,
            dryRun,
            changed: patched.changed,
            created: patched.created,
            issues: patched.issues,
          };
          if (dryRun) return result;
          qc.setQueryData<DraftView>(key, (old) =>
            old
              ? {
                  ...old,
                  rev: patched.rev,
                  doc: patched.doc,
                  playback: patched.playback,
                  issues: [...patched.issues.introduced, ...patched.issues.existing],
                  dirty: true,
                  can_undo: true,
                  can_redo: false,
                }
              : old,
          );
          // Media (audio, thumbnails) is not in the write result: refresh it in the background.
          void qc.invalidateQueries({ queryKey: key });
          flash(patched.changed);
          const count = patched.issues.introduced.length;
          if (count > 0) setUiState(qc, videoId, { introduced: { id: nextNoticeId(), count } });
          return result;
        }
        if (res.response.status === 409 && isStaleRev(res.error)) {
          const stale = res.error;
          const latest = asSchema("DraftView", stale.draft);
          if (!dryRun) qc.setQueryData<DraftView>(key, latest);
          rev = latest.rev;
          if (stale.conflicts.length === 0 || dryRun) {
            if (attempt === 0) continue;
            break;
          }
          const ids = stale.conflicts.map((c) => c.id);
          const names = joinNames(ids.map((id) => describeItem([latest.doc, before.doc], id)));
          const text = `${capitalize(names)} changed while you were editing; your change was not applied.`;
          setUiState(qc, videoId, { conflict: { id: nextNoticeId(), ops, ids, text } });
          flash(ids);
          return { ok: false, message: text, conflicts: stale.conflicts };
        }
        const message = errorMessage(res.error, "That change could not be applied.");
        if (!dryRun) notify(message, "error");
        return { ok: false, message };
      }
      const message = "The draft keeps changing. Try again in a moment.";
      if (!dryRun) notify(message, "error");
      return { ok: false, message };
    },
    [videoId, qc, flash, notify],
  );

  const mutation = useMutation({
    mutationFn: (ops: Op[]) => send(ops, false),
    onError: () => notify("Could not reach the server.", "error"),
  });

  const { mutateAsync } = mutation;
  const apply = useCallback(
    async (ops: Op[], options: ApplyOptions = {}): Promise<ApplyResult> => {
      if (view.kind !== "draft") return { ok: false, message: "This version is read-only." };
      return options.dryRun ? send(ops, true) : mutateAsync(ops);
    },
    [mutateAsync, send, view.kind],
  );
  return { apply, pending: mutation.isPending };
}

/** Undo / redo, each one draft rev. A 409 carries the current draft, which the cache takes. */
export function useHistory() {
  const { videoId, notify } = useEditor();
  const qc = useQueryClient();
  const step = useMutation({
    mutationFn: async (dir: "undo" | "redo") => {
      const key = draftKey(videoId);
      const current = qc.getQueryData<DraftView>(key);
      if (!current) return;
      const path =
        dir === "undo" ? "/videos/{video_id}/draft/undo" : "/videos/{video_id}/draft/redo";
      const res = await fetchClient.POST(path, {
        params: { path: { video_id: videoId } },
        body: { base_rev: current.rev },
      });
      if (res.data) {
        qc.setQueryData(key, asSchema("DraftView", res.data));
      } else if (isStaleRev(res.error)) {
        qc.setQueryData(key, asSchema("DraftView", res.error.draft));
        notify(`The draft changed just now. Check it, then ${dir} again.`, "error");
      } else {
        await qc.invalidateQueries({ queryKey: key });
        notify(errorMessage(res.error, `Could not ${dir}.`), "error");
      }
    },
  });
  return {
    undo: () => step.mutate("undo"),
    redo: () => step.mutate("redo"),
    pending: step.isPending,
  };
}

/** Save the draft as a version (design §10: parent = the draft's base version). */
export function useSaveVersion() {
  const { videoId, notify } = useEditor();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (name: string) => {
      const current = qc.getQueryData<DraftView>(draftKey(videoId));
      if (!current) throw new Error("The draft is not loaded yet.");
      const res = await fetchClient.POST("/videos/{video_id}/versions", {
        params: { path: { video_id: videoId } },
        body: { base_rev: current.rev, name },
      });
      if (isStaleRev(res.error)) {
        qc.setQueryData(draftKey(videoId), asSchema("DraftView", res.error.draft));
        throw new Error("The draft changed just now. Check it, then save again.");
      }
      if (!res.data) throw new Error(errorMessage(res.error, "Could not save the version."));
      return res.data;
    },
    onSuccess: async (v) => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: draftKey(videoId) }),
        qc.invalidateQueries({ queryKey: versionsKey(videoId) }),
      ]);
      notify(`Saved v${v.n}`, "success");
    },
    onError: (e) => notify(e.message, "error"),
  });
}

/**
 * Load a version into the draft. Restore = checkout + save; branch = checkout + keep editing.
 * Resolves "unsaved" when the draft has unsaved changes and `discard` was false (ask, then retry).
 */
export function useCheckout() {
  const { videoId, notify, backToDraft } = useEditor();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ versionId, discard }: { versionId: string; discard: boolean }) => {
      const res = await fetchClient.POST("/videos/{video_id}/draft/checkout", {
        params: { path: { video_id: videoId } },
        body: { version_id: versionId, discard },
      });
      if (res.data) {
        qc.setQueryData(draftKey(videoId), asSchema("DraftView", res.data));
        backToDraft();
        return "ok" as const;
      }
      if (res.response.status === 409) return "unsaved" as const;
      throw new Error(errorMessage(res.error, "Could not open that version."));
    },
    onError: (e) => notify(e.message, "error"),
  });
}
