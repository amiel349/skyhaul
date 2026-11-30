// Fake endpoints for missions, served from the fake mission table.
import { http, HttpResponse } from "msw";
import type { ApiError, MissionState } from "../../src/api/types";
import { apiUrl, type Body, type Ok } from "../api";
import { fakeDb } from "../fake-db";
import type { RespondWithOptions } from "./commands";

export type MissionWrite = "create" | "start" | "cancel" | "abort";

const errorCodes: Record<number, string> = {
  403: "forbidden",
  409: "mission_live",
  422: "validation_failed",
  503: "command_not_sent",
};

const PATHS: Record<MissionWrite, string> = {
  create: "/missions",
  start: "/missions/:id/start",
  cancel: "/missions/:id/cancel",
  abort: "/missions/:id/abort",
};

/** `status` null: the happy path. A `gate` holds the answer back. */
function write(action: MissionWrite, status: number | null, options: RespondWithOptions = {}) {
  return http.post(apiUrl(PATHS[action]), async ({ params, request }) => {
    const id = params.id === undefined ? null : String(params.id);
    const body: unknown = action === "create" || action === "abort" ? await request.json() : null;
    fakeDb.missions.requests.push({ action, id, body, idempotencyKey: request.headers.get("Idempotency-Key") });
    if (options.gate) await options.gate;
    if (status !== null) {
      const error: ApiError = {
        error: errorCodes[status] ?? "error",
        detail: options.detail ?? "Error",
        fields: options.fields,
        request_id: "00000000-0000-4000-8000-0000000000f3",
      };
      return HttpResponse.json(error, { status });
    }
    if (action === "create") {
      const mission = fakeDb.missions.create(body as Body<"/missions", "post">);
      return HttpResponse.json<Ok<"/missions", "post", 201>>({ mission, commands: [] }, { status: 201 });
    }
    const current = fakeDb.missions.missions.get(id ?? "");
    if (!current) return new HttpResponse(null, { status: 404 });
    if (action === "cancel") {
      return HttpResponse.json<Ok<"/missions/{mission_id}/cancel", "post">>(
        fakeDb.missions.move(current.id, "CANCELLED"),
      );
    }
    // Abort leaves the state: the mission ends when the drone reports it.
    const mission = action === "start" ? fakeDb.missions.move(current.id, "DISPATCHING") : current;
    return HttpResponse.json<Ok<"/missions/{mission_id}/start", "post", 202>>(
      { mission, commands: [] },
      { status: 202 },
    );
  });
}

export const missionEndpoints = {
  /** Registered once for every test by the browser setup. */
  happyPath: [
    http.get(apiUrl("/missions"), ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.missions.listed.push(query);
      const state = query.get("state") as MissionState | null;
      const droneId = query.get("drone_id");
      const items = [...fakeDb.missions.missions.values()].filter(
        (m) => (!state || m.state === state) && (!droneId || m.drone_id === droneId),
      );
      return HttpResponse.json<Ok<"/missions", "get">>({ items, next_cursor: null });
    }),
    http.get(apiUrl("/missions/:id"), ({ params }) => {
      const mission = fakeDb.missions.missions.get(String(params.id));
      if (!mission) return new HttpResponse(null, { status: 404 });
      return HttpResponse.json<Ok<"/missions/{mission_id}", "get">>(mission);
    }),
    http.get(apiUrl("/missions/:id/events"), ({ params }) =>
      HttpResponse.json<Ok<"/missions/{mission_id}/events", "get">>({
        items: fakeDb.missions.events.filter((e) => e.mission_id === String(params.id)),
        next_cursor: null,
      }),
    ),
    write("create", null),
    write("start", null),
    write("cancel", null),
    write("abort", null),
  ],
  /** Override: the write answers an error `status`. Use with `worker.use(...)`. */
  respondWith(action: MissionWrite, status: number, options: RespondWithOptions = {}) {
    return write(action, status, options);
  },
  /** Override: the happy path, held back until the gate opens. */
  holdBack(action: MissionWrite, gate: Promise<void>) {
    return write(action, null, { gate });
  },
};
