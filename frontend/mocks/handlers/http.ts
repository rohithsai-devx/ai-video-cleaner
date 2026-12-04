import { HttpResponse } from "msw";
import { createOpenApiHttp } from "openapi-msw";
import type { paths } from "@/api/generated/schema";

/** Typed handlers: paths, params, bodies and responses all come from the generated contract. */
export const http = createOpenApiHttp<paths>({ baseUrl: "/api" });

/** 404 { code, message } (not every route declares a 404 in the contract, hence untyped). */
export function notFound(what: string): HttpResponse<string> {
  return HttpResponse.json(
    { code: "not_found", message: `${what} not found` },
    { status: 404 },
  ) as unknown as HttpResponse<string>;
}
