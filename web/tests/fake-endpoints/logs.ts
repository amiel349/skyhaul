// Fake endpoints for the Logs page: GET /commands and GET /mission-events, newest first, with the server's
// filters (ADR 0024). The fake does not know roles: a test that needs the 403 uses `failWith(403)`.
import { http, HttpResponse } from "msw";
import type { ApiError, CommandLogEntry, MissionEventLogEntry } from "../../src/api/types";
import { apiUrl, type Ok } from "../api";
import { fakeDb } from "../fake-db";

const newestFirst = <T extends { id: string | number }>(items: T[], time: (item: T) => string): T[] =>
  [...items].sort((a, b) => (time(a) === time(b) ? (a.id < b.id ? 1 : -1) : time(a) < time(b) ? 1 : -1));

/** `since` is inclusive and `until` exclusive, as on the server. */
const inRange = (time: string, query: URLSearchParams): boolean => {
  const since = query.get("since");
  const until = query.get("until");
  return (!since || Date.parse(time) >= Date.parse(since)) && (!until || Date.parse(time) < Date.parse(until));
};

const failure = (status: number): Response =>
  HttpResponse.json<ApiError>(
    { error: status === 403 ? "forbidden" : "internal_error", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f6" },
    { status },
  );

function commandsFor(query: URLSearchParams): CommandLogEntry[] {
  return newestFirst(
    fakeDb.logs.commands.filter(
      (c) =>
        (!query.get("drone_id") || c.drone_id === query.get("drone_id")) &&
        (!query.get("type") || c.type === query.get("type")) &&
        (!query.get("status") || c.status === query.get("status")) &&
        inRange(c.created_at, query),
    ),
    (c) => c.created_at,
  );
}

function eventsFor(query: URLSearchParams): MissionEventLogEntry[] {
  return newestFirst(
    fakeDb.logs.events.filter(
      (e) =>
        (!query.get("mission_id") || e.mission_id === query.get("mission_id")) &&
        (!query.get("drone_id") || e.drone_id === query.get("drone_id")) &&
        (!query.get("kind") || e.kind === query.get("kind")) &&
        inRange(e.ts, query),
    ),
    (e) => e.ts,
  );
}

const commandsPath = apiUrl("/commands");
const eventsPath = apiUrl("/mission-events");

export const logEndpoints = {
  /** Registered once for every test by the browser setup. */
  happyPath: [
    http.get(commandsPath, ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.logs.listedCommands.push(query);
      return HttpResponse.json<Ok<"/commands", "get">>({ items: commandsFor(query), next_cursor: null });
    }),
    http.get(eventsPath, ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.logs.listedEvents.push(query);
      return HttpResponse.json<Ok<"/mission-events", "get">>({ items: eventsFor(query), next_cursor: null });
    }),
  ],
  /** Override: both lists answer `status` (403 for a role that may not read the logs). */
  failWith(status: number) {
    return [http.get(commandsPath, () => failure(status)), http.get(eventsPath, () => failure(status))];
  },
  /** Override: GET /commands answers `first` with a next_cursor, and the request carrying a cursor answers `second`. */
  pagedCommands(first: CommandLogEntry[], second: CommandLogEntry[]) {
    return http.get(commandsPath, ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.logs.listedCommands.push(query);
      return query.get("cursor")
        ? HttpResponse.json<Ok<"/commands", "get">>({ items: second, next_cursor: null })
        : HttpResponse.json<Ok<"/commands", "get">>({ items: first, next_cursor: "page-2" });
    });
  },
  /** Override: GET /commands answers `first` with a next_cursor, and the request carrying a cursor fails with a 500. */
  pagedCommandsFailingMore(first: CommandLogEntry[]) {
    return http.get(commandsPath, ({ request }): Response => {
      const query = new URL(request.url).searchParams;
      fakeDb.logs.listedCommands.push(query);
      return query.get("cursor")
        ? failure(500)
        : HttpResponse.json<Ok<"/commands", "get">>({ items: first, next_cursor: "page-2" });
    });
  },
  /** Override: the first GET /commands answers `first` with a cursor; every later one fails with a 500. */
  pagedCommandsThenFailing(first: CommandLogEntry[]) {
    let calls = 0;
    return http.get(commandsPath, ({ request }): Response => {
      fakeDb.logs.listedCommands.push(new URL(request.url).searchParams);
      calls += 1;
      return calls === 1
        ? HttpResponse.json<Ok<"/commands", "get">>({ items: first, next_cursor: "page-2" })
        : failure(500);
    });
  },
  /** Override: GET /mission-events answers `first` with a next_cursor, and the request carrying a cursor answers `second`. */
  pagedEvents(first: MissionEventLogEntry[], second: MissionEventLogEntry[]) {
    return http.get(eventsPath, ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.logs.listedEvents.push(query);
      return query.get("cursor")
        ? HttpResponse.json<Ok<"/mission-events", "get">>({ items: second, next_cursor: null })
        : HttpResponse.json<Ok<"/mission-events", "get">>({ items: first, next_cursor: "page-2" });
    });
  },
  /**
   * Override: GET /commands answers a request with `drone_id=<slowDrone>` only after `release()` is called
   * and every other request at once. It lets a test change the filter while an older answer is on its way.
   * `sent()` is true once the slow answer has been sent, so a test can wait for it before it asserts.
   */
  slowCommandsOf(slowDrone: string | null) {
    let release = (): void => {};
    let sent = false;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const handler = http.get(commandsPath, async ({ request }) => {
      const query = new URL(request.url).searchParams;
      fakeDb.logs.listedCommands.push(query);
      if (query.get("drone_id") === slowDrone) {
        await gate;
        sent = true;
      }
      return HttpResponse.json<Ok<"/commands", "get">>({ items: commandsFor(query), next_cursor: null });
    });
    return { handler, release: () => release(), sent: () => sent };
  },
};
