"use client";

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import type { Op } from "@/api/types";
import { useEditor } from "../state/editor-store";

/**
 * Small editor-chrome state shared between the write path (useApplyOps) and the top bar, kept in the
 * react-query cache so it needs no extra provider: anything under a QueryClientProvider can read it.
 */

/** A user write the server refused because the same items changed since its base rev. */
export type ConflictNotice = {
  id: number;
  /** The ops the user sent; "Apply mine on top" resends them on the latest rev. */
  ops: Op[];
  /** The conflicting item / resource ids (flashed when raised). */
  ids: string[];
  /** The user-facing sentence: `<what> changed while you were editing; your change was not applied`. */
  text: string;
};

/** A successful user write that introduced issues ("This change introduced N issues"). */
export type IntroducedNotice = { id: number; count: number };

type UiState = {
  conflict: ConflictNotice | null;
  introduced: IntroducedNotice | null;
  issuesOpen: boolean;
};

const INITIAL: UiState = { conflict: null, introduced: null, issuesOpen: false };

function uiKey(videoId: string) {
  return ["editor-ui", videoId] as const;
}

let noticeId = 0;
export function nextNoticeId(): number {
  noticeId += 1;
  return noticeId;
}

export function setUiState(qc: QueryClient, videoId: string, patch: Partial<UiState>) {
  qc.setQueryData<UiState>(uiKey(videoId), (old) => ({ ...(old ?? INITIAL), ...patch }));
}

export function useUiState(): [UiState, (patch: Partial<UiState>) => void] {
  const { videoId } = useEditor();
  const qc = useQueryClient();
  const key = uiKey(videoId);
  const { data } = useQuery({
    queryKey: key,
    queryFn: () => qc.getQueryData<UiState>(key) ?? INITIAL,
    initialData: INITIAL,
    staleTime: Infinity,
    gcTime: Infinity,
  });
  const set = useCallback(
    (patch: Partial<UiState>) => setUiState(qc, videoId, patch),
    [qc, videoId],
  );
  return [data, set];
}
