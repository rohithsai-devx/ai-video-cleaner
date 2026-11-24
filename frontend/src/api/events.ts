import type { components } from "./generated/schema";

type Schemas = components["schemas"];

export type RunEvent =
  | { type: "run.status"; data: Schemas["RunStatusEvent"] }
  | { type: "run.proposal_ready"; data: Schemas["RunProposalReadyEvent"] }
  | { type: "run.progress"; data: Schemas["RunProgressEvent"] }
  | { type: "run.done"; data: Schemas["RunDoneEvent"] }
  | { type: "run.failed"; data: Schemas["RunFailedEvent"] }
  // A Fix with AI failed; the run is back in review on its last good version, so the stream stays open.
  | { type: "run.fix_failed"; data: Schemas["RunFailedEvent"] };

const NAMES: RunEvent["type"][] = [
  "run.status",
  "run.proposal_ready",
  "run.progress",
  "run.done",
  "run.failed",
  "run.fix_failed",
];

/** Checks the envelope of one SSE payload; null when it is not a JSON object. */
function toRunEvent(type: RunEvent["type"], data: unknown): RunEvent | null {
  if (typeof data !== "object" || data === null) return null;
  // SAFETY: the server serializes each named event from the schema model of the same name
  // (backend/app/contracts/events.py), which is what the generated types describe.
  return { type, data } as RunEvent;
}

type Handlers = {
  onEvent: (event: RunEvent) => void;
  /**
   * The connection dropped. With `closed` false, EventSource reconnects by itself; with `closed` true
   * (a non-2xx reconnect, e.g. 401 or 404) it has given up and the caller must reopen or show stale state.
   */
  onError: (closed: boolean) => void;
};

/** Opens the run's SSE stream through the same-origin /api proxy. Returns a function that closes it. */
export function openRunEvents(runId: string, { onEvent, onError }: Handlers): () => void {
  const source = new EventSource(`/api/runs/${runId}/events`);
  let open = true;
  const close = () => {
    open = false;
    source.close();
  };

  for (const type of NAMES) {
    source.addEventListener(type, (message) => {
      if (!open) return;
      if (typeof message.data !== "string") return;
      let event: RunEvent | null;
      try {
        event = toRunEvent(type, JSON.parse(message.data));
      } catch {
        return;
      }
      if (!event) return;
      onEvent(event);
      const cancelled = event.type === "run.status" && event.data.status === "cancelled";
      if (event.type === "run.done" || event.type === "run.failed" || cancelled) close();
    });
  }
  source.onerror = () => {
    if (open) onError(source.readyState === EventSource.CLOSED);
  };
  return close;
}
