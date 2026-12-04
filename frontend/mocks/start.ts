import { getResponse } from "msw";
import { installTransport } from "@/api/transport";
import { handlers } from "./handlers/all-handlers";
import { resetMocks } from "./seed";

/**
 * Entry point of the dev-only mock layer (loaded by src/app/mock-gate.tsx when
 * NEXT_PUBLIC_STEPWISE_MOCKS=1 in development). No service worker: handlers run in-process inside the
 * fetch function installed as the app's transport; requests no handler matches go to the real fetch.
 */
export const MOCK_MARKER = "STEPWISE_MOCK_LAYER";

const realFetch: typeof fetch = (input, init) => globalThis.fetch(input, init);

function absolute(input: RequestInfo | URL): RequestInfo | URL {
  if (typeof input !== "string" || /^[a-z]+:/i.test(input)) return input;
  const origin = typeof location !== "undefined" ? location.origin : "http://localhost";
  return new URL(input, origin).href;
}

/** The mock transport: msw handlers first, the network for everything else. */
export const mockFetch: typeof fetch = async (input, init) => {
  const request = new Request(absolute(input), init);
  const response = await getResponse(handlers, request);
  return response ?? realFetch(input, init);
};

let started = false;

export async function startMocks(): Promise<void> {
  if (started) return;
  started = true;
  resetMocks();
  installTransport(mockFetch);
  if (typeof document !== "undefined") document.cookie = "stepwise_session=mock; path=/";
  console.info(
    `%c${MOCK_MARKER}%c Stepwise is running on the dev mock layer (frontend/mocks): no backend, seeded fixtures.`,
    "background:#7c5cff;color:#fff;padding:2px 6px;border-radius:3px",
    "",
  );
}
