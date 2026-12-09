// Fake endpoints for alerts: GET /alerts (honours `open`, `drone_id` and `severity`), ack, and removal
// (DELETE one; POST /alerts/remove with dry_run and expected, ADR 0020).
import { http, HttpResponse } from "msw";
import type {
  Alert,
  AlertFilter,
  AlertRemovePreview,
  AlertRemoveRequest,
  AlertRemoveResult,
  ApiError,
} from "../../src/api/types";
import { apiUrl, type Body, type Ok } from "../api";
import { fakeDb } from "../fake-db";

const BULK_CAP = 500;

/** The server's filter: every given field must match. Written again on purpose, not imported from the store. */
function matching(filter: AlertFilter): Alert[] {
  return fakeDb.alerts.alerts.filter(
    (a) =>
      (filter.drone_id === undefined || a.drone_id === filter.drone_id) &&
      (filter.severity === undefined || a.severity === filter.severity) &&
      (filter.open === undefined || filter.open === (a.cleared_at === null)),
  );
}

/** Typed as a plain Response so one handler can answer a result or an error. */
function removalError(status: number): Response {
  const codes: Record<number, string> = { 403: "forbidden", 404: "not_found", 409: "alerts_changed" };
  return HttpResponse.json<ApiError>(
    { error: codes[status] ?? "internal_error", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f2" },
    { status },
  );
}

const errorCodes: Record<number, string> = { 403: "forbidden", 404: "not_found", 409: "already_acknowledged" };

export const alertEndpoints = {
  /** Registered once for every test by the browser setup. */
  happyPath: [
    http.get(apiUrl("/alerts"), ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.alerts.listed.push(query);
      const open = query.get("open");
      const items = matching({
        drone_id: query.get("drone_id") ?? undefined,
        // Whatever the client sends: an unknown severity simply matches nothing.
        severity: (query.get("severity") as AlertFilter["severity"] | null) ?? undefined,
        open: open === null ? undefined : open === "true",
      });
      return HttpResponse.json<Ok<"/alerts", "get">>({ items, next_cursor: null });
    }),
    http.post(apiUrl("/alerts/:id/ack"), ({ params }) => {
      const id = String(params.id);
      fakeDb.alerts.acked.push(id);
      const alert = fakeDb.alerts.acknowledge(id);
      if (!alert) return new HttpResponse(null, { status: 404 });
      return HttpResponse.json<Ok<"/alerts/{alert_id}/ack", "post">>(alert);
    }),
    http.delete(apiUrl("/alerts/:id"), ({ params }) => {
      const id = String(params.id);
      fakeDb.alerts.deleted.push(id);
      if (!fakeDb.alerts.find(id) && !fakeDb.alerts.gone.has(id)) return removalError(404);
      fakeDb.alerts.remove(id);
      return new HttpResponse(null, { status: 204 });
    }),
    http.post(apiUrl("/alerts/remove"), async ({ request }) => {
      // The body is what the generated client sent, typed by the same contract.
      const body = (await request.json()) as Body<"/alerts/remove", "post">;
      fakeDb.alerts.bulkRemovals.push(body);
      const all = matching(body.filter).sort((a, b) => (a.raised_at < b.raised_at ? 1 : -1));
      const ids = all.slice(0, BULK_CAP).map((a) => a.id);
      const capped = all.length > BULK_CAP;
      if (body.dry_run) return HttpResponse.json<AlertRemovePreview>({ matched: ids.length, capped });
      if (body.expected !== undefined && body.expected !== ids.length) return removalError(409);
      fakeDb.alerts.remove(...ids);
      return HttpResponse.json<AlertRemoveResult>({ removed: ids.length, capped });
    }),
  ],
  /** Override: DELETE of these ids answers `status`; any other id falls through to the happy path. */
  failRemovalOf(ids: string[], status: number) {
    return http.delete(apiUrl("/alerts/:id"), ({ params }) => {
      const id = String(params.id);
      if (!ids.includes(id)) return undefined;
      fakeDb.alerts.deleted.push(id);
      return removalError(status);
    });
  },
  /**
   * Override: after `allowed` DELETEs went through, every one answers 429 (with Retry-After when given).
   * The ones that went through fall through to the happy path.
   */
  rateLimitRemovalsAfter(allowed: number, retryAfterS?: number) {
    let calls = 0;
    return http.delete(apiUrl("/alerts/:id"), ({ params }) => {
      calls += 1;
      if (calls <= allowed) return undefined;
      fakeDb.alerts.deleted.push(String(params.id));
      return HttpResponse.json<ApiError>(
        { error: "rate_limited", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f4" },
        { status: 429, headers: retryAfterS ? { "Retry-After": String(retryAfterS) } : {} },
      );
    });
  },
  /** Override: GET /alerts answers `first` with a next_cursor, and the request carrying that cursor fails with a 500. */
  pagedListFailingMore(first: Alert[]) {
    return http.get(apiUrl("/alerts"), ({ request }): Response => {
      const query = new URL(request.url).searchParams;
      fakeDb.alerts.listed.push(query);
      if (!query.get("cursor")) return HttpResponse.json<Ok<"/alerts", "get">>({ items: first, next_cursor: "page-2" });
      return HttpResponse.json<ApiError>(
        { error: "internal_error", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f5" },
        { status: 500 },
      );
    });
  },
  /** Override: GET /alerts is never answered, so a screen can be seen while it is still loading. */
  hangList() {
    return http.get(apiUrl("/alerts"), () => new Promise<Response>(() => undefined));
  },
  /** Override: GET /alerts answers `status` with an error body. */
  failListWith(status: number) {
    return http.get(apiUrl("/alerts"), () =>
      HttpResponse.json<ApiError>(
        { error: "internal_error", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f3" },
        { status },
      ),
    );
  },
  /**
   * Override: GET /alerts answers `first` with a next_cursor, and the request carrying that cursor
   * answers `second` (the last page). Use with `worker.use(...)`.
   */
  pagedList(first: Alert[], second: Alert[]) {
    return http.get(apiUrl("/alerts"), ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.alerts.listed.push(query);
      return query.get("cursor")
        ? HttpResponse.json<Ok<"/alerts", "get">>({ items: second, next_cursor: null })
        : HttpResponse.json<Ok<"/alerts", "get">>({ items: first, next_cursor: "page-2" });
    });
  },
  /** Override: DELETE and every POST /alerts/remove (dry runs too) answer `status`; nothing is removed. */
  failRemovalWith(status: number) {
    return [
      http.delete(apiUrl("/alerts/:id"), ({ params }) => {
        fakeDb.alerts.deleted.push(String(params.id));
        return removalError(status);
      }),
      http.post(apiUrl("/alerts/remove"), () => removalError(status)),
    ];
  },
  /** Override: a real removal ran into the cap. The fake table is left as it is: those rows "remain". */
  removeCapped() {
    return http.post(apiUrl("/alerts/remove"), async ({ request }) => {
      const body = (await request.clone().json()) as AlertRemoveRequest; // sent by the generated client
      if (body.dry_run) return undefined;
      fakeDb.alerts.bulkRemovals.push(body);
      return HttpResponse.json<AlertRemoveResult>({ removed: BULK_CAP, capped: true });
    });
  },
  /** Override: the server matches more than one call removes. A real removal falls through to the happy path. */
  previewCapped() {
    return http.post(apiUrl("/alerts/remove"), async ({ request }) => {
      const body = (await request.clone().json()) as AlertRemoveRequest; // sent by the generated client
      if (!body.dry_run) return undefined;
      fakeDb.alerts.bulkRemovals.push(body);
      return HttpResponse.json<AlertRemovePreview>({ matched: BULK_CAP, capped: true });
    });
  },
  /**
   * Override: POST ack answers `status` with an error body. For 409 the alert is first acknowledged by
   * someone else, as in the real race. Use with `worker.use(...)`.
   */
  respondWith(status: number, options: { acknowledgedBy?: string } = {}) {
    return http.post(apiUrl("/alerts/:id/ack"), ({ params }) => {
      const id = String(params.id);
      fakeDb.alerts.acked.push(id);
      if (status === 409) fakeDb.alerts.acknowledge(id, options.acknowledgedBy ?? "00000000-0000-4000-8000-000000000002");
      const error: ApiError = {
        error: errorCodes[status] ?? "error",
        detail: "Error",
        request_id: "00000000-0000-4000-8000-0000000000f1",
      };
      return HttpResponse.json(error, { status });
    });
  },
};
