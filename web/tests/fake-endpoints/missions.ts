// Fake endpoints for missions, served from the fake mission table.
import { http, HttpResponse } from "msw";
import type { ApiError, Command, Mission, MissionState } from "../../src/api/types";
import { apiUrl, type Body, type Ok } from "../api";
import { fakeDb } from "../fake-db";
import { commandFaketory } from "../faketories";
import type { RespondWithOptions } from "./commands";

export type MissionWrite = "create" | "start" | "cancel" | "abort" | "rename" | "remove";

const errorCodes: Record<number, string> = {
  403: "forbidden",
  404: "not_found",
  409: "mission_live",
  422: "validation_failed",
  503: "command_not_sent",
};

const PATHS: Record<MissionWrite, string> = {
  create: "/missions",
  start: "/missions/:id/start",
  cancel: "/missions/:id/cancel",
  abort: "/missions/:id/abort",
  rename: "/missions/:id",
  remove: "/missions/:id",
};

/** `status` null: the happy path. A `gate` holds the answer back. */
function write(action: MissionWrite, status: number | null, options: RespondWithOptions = {}) {
  const method = action === "rename" ? http.patch : action === "remove" ? http.delete : http.post;
  return method(apiUrl(PATHS[action]), async ({ params, request }) => {
    const id = params.id === undefined ? null : String(params.id);
    const body: unknown = action === "create" || action === "abort" || action === "rename" ? await request.json() : null;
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
    if (action === "rename") {
      const { name } = body as Body<"/missions/{mission_id}", "patch">;
      return HttpResponse.json<Ok<"/missions/{mission_id}", "patch">>(fakeDb.missions.move(current.id, current.state, { name }));
    }
    if (action === "remove") {
      if (current.state === "DISPATCHING" || current.state === "ACTIVE") {
        return HttpResponse.json<ApiError>(
          { error: "mission_live", detail: "Abort it first", request_id: "00000000-0000-4000-8000-0000000000f3" },
          { status: 409 },
        );
      }
      fakeDb.missions.missions.delete(current.id);
      return new HttpResponse(null, { status: 204 });
    }
    if (action === "cancel") {
      return HttpResponse.json<Ok<"/missions/{mission_id}/cancel", "post">>(
        fakeDb.missions.move(current.id, "CANCELLED"),
      );
    }
    // Abort leaves the state: the mission ends when the drone reports it.
    if (action === "abort") {
      const { action: type, target } = body as Body<"/missions/{mission_id}/abort", "post">;
      const command = commandFaketory.build({
        id: `mission-command-${fakeDb.missions.requests.length}`,
        drone_id: current.drone_id,
        mission_id: current.id,
        type,
        // The generated Command payload is unstructured.
        payload: target ? { ...target, abort_mission: true } as unknown as Command["payload"] : {},
      });
      fakeDb.commands.add(command);
      return HttpResponse.json<Ok<"/missions/{mission_id}/abort", "post", 202>>(
        { mission: current, commands: [command] },
        { status: 202 },
      );
    }
    const mission = fakeDb.missions.move(current.id, "DISPATCHING");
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
    write("rename", null),
    write("remove", null),
  ],
  /** Override: the write answers an error `status`. Use with `worker.use(...)`. */
  respondWith(action: MissionWrite, status: number, options: RespondWithOptions = {}) {
    return write(action, status, options);
  },
  /** Override: GET /missions answers `status` with an error body. */
  failListWith(status: number) {
    return http.get(apiUrl("/missions"), () =>
      HttpResponse.json<ApiError>(
        { error: "internal_error", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f3" },
        { status },
      ),
    );
  },
  /** Override: GET /missions answers `first` with a next_cursor, and the request carrying that cursor answers `second`. */
  pagedList(first: Mission[], second: Mission[]) {
    return http.get(apiUrl("/missions"), ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.missions.listed.push(query);
      return query.get("cursor")
        ? HttpResponse.json<Ok<"/missions", "get">>({ items: second, next_cursor: null })
        : HttpResponse.json<Ok<"/missions", "get">>({ items: first, next_cursor: "page-2" });
    });
  },
  /** Override: the DELETE of these ids answers `status`; the others fall through to the happy path. */
  failRemovalOf(ids: string[], status: number) {
    return http.delete(apiUrl("/missions/:id"), ({ params }) => {
      const id = String(params.id);
      if (!ids.includes(id)) return undefined;
      fakeDb.missions.requests.push({ action: "remove", id, body: null, idempotencyKey: null });
      return HttpResponse.json<ApiError>(
        { error: "forbidden", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f3" },
        { status },
      );
    });
  },
  /** Override: after `allowed` DELETEs went through, every one answers 429 (with Retry-After when given). */
  rateLimitRemovalsAfter(allowed: number, retryAfterS?: number) {
    let calls = 0;
    return http.delete(apiUrl("/missions/:id"), ({ params }) => {
      calls += 1;
      if (calls <= allowed) return undefined;
      fakeDb.missions.requests.push({ action: "remove", id: String(params.id), body: null, idempotencyKey: null });
      return HttpResponse.json<ApiError>(
        { error: "rate_limited", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f4" },
        { status: 429, headers: retryAfterS ? { "Retry-After": String(retryAfterS) } : {} },
      );
    });
  },
  /** Override: the happy path, held back until the gate opens. */
  holdBack(action: MissionWrite, gate: Promise<void>) {
    return write(action, null, { gate });
  },
};
