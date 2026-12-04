/**
 * A text/event-stream Response that stays open: replays `initial` frames, then pushes every event the
 * subscription delivers, until the request's AbortSignal fires (then the stream errors with AbortError,
 * which is what a real aborted fetch does to its reader).
 */
export type SseFrame = { event: { type: string }; id: string | null };

function encodeFrame({ event, id }: SseFrame): string {
  const idLine = id === null ? "" : `id: ${id}\n`;
  return `event: ${event.type}\n${idLine}data: ${JSON.stringify(event)}\n\n`;
}

export function sseResponse(
  signal: AbortSignal,
  initial: SseFrame[],
  subscribe: (push: (frame: SseFrame) => void) => () => void,
): Response {
  const encoder = new TextEncoder();
  let cleanup = () => {};
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      let open = true;
      const push = (frame: SseFrame) => {
        if (open) controller.enqueue(encoder.encode(encodeFrame(frame)));
      };
      controller.enqueue(encoder.encode(": connected\n\n"));
      for (const f of initial) push(f);
      const unsubscribe = subscribe(push);
      const keepAlive = setInterval(() => {
        if (open) controller.enqueue(encoder.encode(": keep-alive\n\n"));
      }, 15_000);
      cleanup = () => {
        if (!open) return;
        open = false;
        clearInterval(keepAlive);
        unsubscribe();
      };
      const onAbort = () => {
        cleanup();
        try {
          controller.error(new DOMException("The stream was aborted", "AbortError"));
        } catch {
          // already closed
        }
      };
      if (signal.aborted) onAbort();
      else signal.addEventListener("abort", onAbort, { once: true });
    },
    cancel() {
      cleanup();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
  });
}
