import createFetchClient from "openapi-fetch";
import createClient from "openapi-react-query";
import { QueryClient } from "@tanstack/react-query";
import type { Readable } from "openapi-typescript-helpers";
import type { components, paths } from "./generated/schema";
import { transportFetch } from "./transport";

// Absolute in the browser (same origin), so requests are also valid where relative URLs are not (tests).
const baseUrl = typeof window === "undefined" ? "/api" : `${window.location.origin}/api`;

export const fetchClient = createFetchClient<paths>({ baseUrl, fetch: transportFetch });

// An expired or missing session: go to sign-in and come back afterwards. The sign-in and sign-up
// calls answer 401 for a wrong password, which the form shows itself, so they are left alone.
fetchClient.use({
  onResponse({ request, response }) {
    if (response.status !== 401 || typeof window === "undefined") return;
    if (new URL(request.url, window.location.origin).pathname.startsWith("/api/auth/")) return;
    const here = `${window.location.pathname}${window.location.search}`;
    // A full page load on purpose: it drops every cached query from the expired session.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign(`/sign-in?next=${encodeURIComponent(here)}`);
  },
});
export const $api = createClient(fetchClient);

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { staleTime: 15_000, retry: 1, refetchOnWindowFocus: false } },
  });
}

type Schemas = components["schemas"];

/**
 * openapi-fetch reads every response through `Readable<T>` (openapi-typescript-helpers 0.1.0),
 * which maps tuples to plain arrays: a `[number, number]` span becomes `number[]`. The server sends
 * the generated schema's exact shape, so this is the one place that restores the tuple types.
 */
export function asSchema<K extends keyof Schemas>(
  _name: K,
  data: Readable<Schemas[K]>,
): Schemas[K] {
  // SAFETY: Readable<T> differs from T here only by that tuple widening; the JSON is T.
  return data as Schemas[K];
}
