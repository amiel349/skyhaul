// Fake endpoints for drones: GET /drones and GET /drones/{id}, served from the fake drone table.
import { http, HttpResponse } from "msw";
import type { ApiError } from "../../src/api/types";
import { apiUrl, type Ok } from "../api";
import { fakeDb } from "../fake-db";

export const droneEndpoints = {
  /** Registered once for every test by the browser setup. */
  happyPath: [
    http.get(apiUrl("/drones"), () =>
      HttpResponse.json<Ok<"/drones", "get">>({ items: fakeDb.drones.list(), next_cursor: null }),
    ),
    http.get(apiUrl("/drones/:id"), ({ params }) => {
      const drone = fakeDb.drones.get(String(params.id));
      if (!drone) return new HttpResponse(null, { status: 404 });
      return HttpResponse.json<Ok<"/drones/{drone_id}", "get">>(drone);
    }),
    http.delete(apiUrl("/drones/:id"), ({ params }) => {
      const id = String(params.id);
      fakeDb.drones.deleted.push(id);
      return fakeDb.drones.remove(id) ? new HttpResponse(null, { status: 204 }) : new HttpResponse(null, { status: 404 });
    }),
  ],
  /** Override: DELETE of these ids answers `status` (with `detail` as the error text) and removes nothing; any other id falls through to the happy path. */
  failDeleteOf(ids: string[], status: number, detail = "Error") {
    return http.delete(apiUrl("/drones/:id"), ({ params }) => {
      const id = String(params.id);
      if (!ids.includes(id)) return undefined;
      fakeDb.drones.deleted.push(id);
      return HttpResponse.json<ApiError>(
        { error: "internal_error", detail, request_id: "00000000-0000-4000-8000-0000000000f6" },
        { status },
      );
    });
  },
  /** Override: after `allowed` DELETEs went through, every one answers 429 (with Retry-After when given). */
  rateLimitDeletesAfter(allowed: number, retryAfterS?: number) {
    let calls = 0;
    return http.delete(apiUrl("/drones/:id"), ({ params }) => {
      calls += 1;
      if (calls <= allowed) return undefined;
      fakeDb.drones.deleted.push(String(params.id));
      return HttpResponse.json<ApiError>(
        { error: "rate_limited", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f7" },
        { status: 429, headers: retryAfterS ? { "Retry-After": String(retryAfterS) } : {} },
      );
    });
  },
  /** Override: GET /drones answers `status` with no body. Use with `worker.use(...)`. */
  respondWith(status: number) {
    return http.get(apiUrl("/drones"), () => new HttpResponse(null, { status }));
  },
  /** Override: GET /drones answers with the fake table only after `gate` resolves (the first load stays running). */
  holdUntil(gate: Promise<void>) {
    return http.get(apiUrl("/drones"), async () => {
      await gate;
      return HttpResponse.json<Ok<"/drones", "get">>({ items: fakeDb.drones.list(), next_cursor: null });
    });
  },
};
