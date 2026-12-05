/**
 * The one network seam. Every request from the browser (API client, uploads, event streams) goes
 * through `transportFetch`, which calls native fetch when the request runs so tests can stub it.
 */
type Fetch = typeof globalThis.fetch;

export const transportFetch: Fetch = (input, init) => globalThis.fetch(input, init);
