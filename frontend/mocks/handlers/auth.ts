import { HttpResponse } from "msw";
import { latency } from "../clock";
import { db } from "../db";
import { http } from "./http";

/**
 * Auth (design §10): sign-in/up always succeed and set the session cookie the Next proxy gate checks;
 * GET /me returns the seeded user. In the real app sign-in goes through a Next route that stores the
 * token in an httpOnly cookie; here the cookie is a plain one.
 */
const setCookie = () => {
  if (typeof document !== "undefined") document.cookie = "stepwise_session=mock; path=/";
};

export const authHandlers = [
  http.post("/auth/signin", async ({ response }) => {
    await latency();
    setCookie();
    return response(200).json({ access_token: "mock", expires_in: 1800, token_type: "bearer" });
  }),
  http.post("/auth/signup", async ({ request, response }) => {
    await latency();
    const body = await request.json();
    if (db.me && body.name)
      db.me = { ...db.me, user: { ...db.me.user, name: body.name, email: body.email } };
    setCookie();
    return response(201).json({ access_token: "mock", expires_in: 1800, token_type: "bearer" });
  }),
  // Served by a Next route (not FastAPI), so it is not in the generated paths.
  http.untyped.post("/api/auth/signout", async () => {
    await latency();
    if (typeof document !== "undefined") {
      document.cookie = "stepwise_session=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT";
    }
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("/me", async ({ response }) => {
    await latency();
    return response(200).json(db.me!);
  }),
];
