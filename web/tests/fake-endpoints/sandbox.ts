// Fake endpoints for the sandbox: GET, POST and DELETE /sandbox over the fake sandbox table.
import { http, HttpResponse } from "msw";
import type { ApiError, SandboxStart } from "../../src/api/types";
import { apiUrl, type Body, type Ok } from "../api";
import { fakeDb } from "../fake-db";

export const errorBody = (error: string): ApiError => ({
  error,
  detail: `Refused: ${error}`,
  request_id: "00000000-0000-4000-8000-0000000000ff",
});

const refuse = (status: number, error: string, headers?: Record<string, string>) =>
  HttpResponse.json(errorBody(error), { status, headers });

/** Off: 404 for everyone, before authentication. On: 401 without a token. */
function guard(request: Request) {
  if (!fakeDb.sandbox.enabled) return refuse(404, "not_found");
  if (!request.headers.get("Authorization")) return refuse(401, "unauthorized");
  return null;
}

export const sandboxEndpoints = {
  availabilityFails() {
    return http.get(apiUrl("/sandbox"), ({ request }) =>
      request.headers.get("Authorization") ? refuse(404, "not_found") : refuse(503, "internal_error"),
    );
  },
  /** Hold the anonymous feature probe while allowing the signed-in request to complete. */
  holdAvailability(entered: () => void, until: Promise<void>) {
    return http.get(apiUrl("/sandbox"), async ({ request }) => {
      if (request.headers.get("Authorization")) return refuse(404, "not_found");
      entered();
      await until;
      return refuse(401, "unauthorized");
    });
  },
  /** Registered once for every test by the browser setup. */
  happyPath: [
    http.get(apiUrl("/sandbox"), ({ request }) => {
      const refused = guard(request);
      if (refused) return refused;
      fakeDb.sandbox.reads += 1;
      const { current } = fakeDb.sandbox;
      return current ? HttpResponse.json<Ok<"/sandbox", "get">>(current) : refuse(404, "not_found");
    }),
    http.post(apiUrl("/sandbox"), async ({ request }) => {
      const refused = guard(request);
      if (refused) return refused;
      const options = (await request.json()) as SandboxStart;
      fakeDb.sandbox.starts.push(options);
      return HttpResponse.json<Ok<"/sandbox", "post", 202>>(fakeDb.sandbox.create(options), { status: 202 });
    }),
    http.delete(apiUrl("/sandbox"), ({ request }) => {
      const refused = guard(request);
      if (refused) return refused;
      fakeDb.sandbox.stops += 1;
      const { current } = fakeDb.sandbox;
      if (!current || current.state === "STOPPED" || current.state === "FAILED") {
        return new HttpResponse(null, { status: 204 });
      }
      return HttpResponse.json<Ok<"/sandbox", "delete", 202>>(
        fakeDb.sandbox.move({ state: "STOPPING", idle_expires_at: null }),
        { status: 202 },
      );
    }),
    http.get(apiUrl("/sandbox/challenge"), ({ request }) => {
      const refused = guard(request);
      if (refused) return refused;
      const { siteKey } = fakeDb.sandbox;
      return siteKey
        ? HttpResponse.json<Ok<"/sandbox/challenge", "get">>({ site_key: siteKey })
        : refuse(404, "not_found");
    }),
    http.post(apiUrl("/sandbox/faults"), async ({ request }) => {
      const refused = guard(request);
      if (refused) return refused;
      const body = (await request.json()) as Body<"/sandbox/faults", "post">;
      fakeDb.sandbox.faults.push(body);
      const { current } = fakeDb.sandbox;
      if (current?.state !== "RUNNING" || !current.drone_ids.includes(body.drone_id)) return refuse(404, "not_found");
      return new HttpResponse(null, { status: 202 });
    }),
  ],
  /** Override: every POST /sandbox/faults is refused. */
  faultRefused(status: number, error: string, options: { retryAfter?: number; gate?: Promise<void> } = {}) {
    return http.post(apiUrl("/sandbox/faults"), async () => {
      if (options.gate) await options.gate;
      return refuse(
        status,
        error,
        options.retryAfter === undefined ? undefined : { "Retry-After": String(options.retryAfter) },
      );
    });
  },
  /** Override: every POST /sandbox is refused. Records the request like the happy path. */
  startRefused(status: number, error: string, options: { retryAfter?: number } = {}) {
    return http.post(apiUrl("/sandbox"), async ({ request }) => {
      fakeDb.sandbox.starts.push((await request.json()) as SandboxStart);
      return refuse(
        status,
        error,
        options.retryAfter === undefined ? undefined : { "Retry-After": String(options.retryAfter) },
      );
    });
  },
  /** Override: GET (or DELETE) /sandbox answers `status`. */
  respondWith(method: "get" | "delete", status: number) {
    return http[method](apiUrl("/sandbox"), () => refuse(status, status === 403 ? "forbidden" : "internal_error"));
  },
};
