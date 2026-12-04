/**
 * The one network seam. Every request from the browser (API client, uploads, event streams) goes
 * through `transportFetch`. Development can install a different transport (the typed mock layer in
 * frontend/mocks, started from app/providers.tsx); production never calls `installTransport`.
 */
type Fetch = typeof globalThis.fetch;

let installed: Fetch | null = null;

export function installTransport(fetchImpl: Fetch): void {
  installed = fetchImpl;
}

export const transportFetch: Fetch = (input, init) =>
  (installed ?? globalThis.fetch.bind(globalThis))(input, init);
