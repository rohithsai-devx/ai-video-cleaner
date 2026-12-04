import "server-only";
import { isAllowedOrigin } from "./origin";
import { clearSessionCookie, setSessionCookie } from "./session";
import { jsonError, upstreamFetch } from "./upstream";

/** The issued token's two fields we use, or null when the upstream body is not a token. */
function readToken(body: unknown): { accessToken: string; expiresIn: number } | null {
  if (typeof body !== "object" || body === null) return null;
  if (!("access_token" in body) || typeof body.access_token !== "string") return null;
  if (!("expires_in" in body) || typeof body.expires_in !== "number") return null;
  return { accessToken: body.access_token, expiresIn: body.expires_in };
}

/**
 * POSTs credentials to FastAPI, stores the issued token in the httpOnly cookie and
 * answers 204. The token never appears in the response body.
 */
export async function exchangeCredentials(
  req: Request,
  upstreamPath: "/auth/signin" | "/auth/signup",
): Promise<Response> {
  if (!isAllowedOrigin(req)) return jsonError(403, "forbidden", "cross-origin request refused");

  let upstream: Response;
  try {
    upstream = await upstreamFetch(upstreamPath, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: await req.text(),
      signal: req.signal,
    });
  } catch (err) {
    console.error("auth upstream failed", err);
    return jsonError(502, "unavailable", "API unavailable");
  }

  if (!upstream.ok) {
    // Error bodies are `{ code, message }`; pass them through for form messages.
    const body = await upstream.text();
    return new Response(body, {
      status: upstream.status,
      headers: {
        "content-type": upstream.headers.get("content-type") ?? "application/json",
        "cache-control": "no-store",
      },
    });
  }

  const token = readToken(await upstream.json().catch(() => null));
  if (!token) {
    console.error("auth upstream answered without a token");
    return jsonError(502, "unavailable", "API unavailable");
  }
  const res = new Response(null, { status: 204, headers: { "cache-control": "no-store" } });
  setSessionCookie(res, req.url, token.accessToken, token.expiresIn);
  return res;
}

export function signOut(req: Request): Response {
  if (!isAllowedOrigin(req)) return jsonError(403, "forbidden", "cross-origin request refused");
  const res = new Response(null, { status: 204, headers: { "cache-control": "no-store" } });
  clearSessionCookie(res, req.url);
  return res;
}
