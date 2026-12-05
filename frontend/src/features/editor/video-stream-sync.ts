import type { QueryClient } from "@tanstack/react-query";

import { draftKey } from "./state/use-draft";

/** Reconcile draft and render caches after (re)connecting the video SSE stream. */
export function reconcileVideoStream(qc: QueryClient, videoId: string) {
  void qc.invalidateQueries({ queryKey: draftKey(videoId) });
  void qc.invalidateQueries({ queryKey: ["get", "/renders/{render_id}"] });
}
