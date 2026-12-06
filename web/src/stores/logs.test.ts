import { createPinia, setActivePinia } from "pinia";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";
import type { ApiError } from "../api/types";
import { logEntryFaketory } from "../../tests/faketories";
import { server, url } from "../../tests/node-server";
import { useLogsStore } from "./logs";

beforeEach(() => setActivePinia(createPinia()));

const command = (id: string) => logEntryFaketory.command({ id });
const event = (id: number) => logEntryFaketory.event({ id });

const failure = (status: number) =>
  HttpResponse.json<ApiError>(
    { error: status === 403 ? "forbidden" : "internal_error", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f3" },
    { status },
  );

/** GET /commands: the first page has a cursor, the page carrying that cursor is the last. */
const pagedCommands = (first: string[], second: string[]) =>
  http.get(url("/commands"), ({ request }) => {
    const hasCursor = new URL(request.url).searchParams.get("cursor") !== null;
    return HttpResponse.json({ items: (hasCursor ? second : first).map(command), next_cursor: hasCursor ? null : "page-2" });
  });

/** An answer for `drone_id=held` that waits for `release()`; any other request is answered at once with `items`. */
function heldFor(held: string, late: string[], items: string[]) {
  let release = (): void => {};
  const gate = new Promise<void>((resolve) => (release = resolve));
  const handler = http.get(url("/commands"), async ({ request }) => {
    if (new URL(request.url).searchParams.get("drone_id") === held) {
      await gate;
      return HttpResponse.json({ items: late.map(command), next_cursor: null });
    }
    return HttpResponse.json({ items: items.map(command), next_cursor: null });
  });
  return { handler, release: () => release() };
}

describe("logs store, commands", () => {
  it("loads the first page and keeps the cursor of the next one", async () => {
    server.use(pagedCommands(["a1"], ["a2"]));
    const store = useLogsStore();

    await store.loadCommands({});

    expect(store.commands.items.map((c) => c.id)).toEqual(["a1"]);
    expect(store.commands.cursor).toBe("page-2");
    expect(store.commands.loaded).toBe(true);
  });

  it("sends every filter as the server's query parameter", async () => {
    let seen = new URLSearchParams();
    server.use(
      http.get(url("/commands"), ({ request }) => {
        seen = new URL(request.url).searchParams;
        return HttpResponse.json({ items: [], next_cursor: null });
      }),
    );
    const store = useLogsStore();

    await store.loadCommands({ droneId: "d1", type: "GOTO", status: "NACKED", since: "2026-01-01T00:00:00.000Z", until: "2026-01-02T00:00:00.000Z" });

    expect(Object.fromEntries(seen)).toEqual({
      drone_id: "d1",
      type: "GOTO",
      status: "NACKED",
      since: "2026-01-01T00:00:00.000Z",
      until: "2026-01-02T00:00:00.000Z",
      limit: "200",
    });
  });

  it("appends the next page and ends when there is no cursor", async () => {
    server.use(pagedCommands(["a1"], ["a2"]));
    const store = useLogsStore();
    await store.loadCommands({});

    await store.moreCommands({});

    expect(store.commands.items.map((c) => c.id)).toEqual(["a1", "a2"]);
    expect(store.commands.cursor).toBeNull();
  });

  it("does not add a row it already holds", async () => {
    server.use(pagedCommands(["a1"], ["a1", "a2"]));
    const store = useLogsStore();
    await store.loadCommands({});

    await store.moreCommands({});

    expect(store.commands.items.map((c) => c.id)).toEqual(["a1", "a2"]);
  });

  it("does not use a cursor that belongs to another filter", async () => {
    server.use(pagedCommands(["a1"], ["a2"]));
    const store = useLogsStore();
    await store.loadCommands({ droneId: "d1" });

    await store.moreCommands({ droneId: "d2" });

    expect(store.commands.items.map((c) => c.id)).toEqual(["a1"]);
  });

  it("drops the rows of the old filter as soon as another filter loads", async () => {
    server.use(pagedCommands(["a1"], []));
    const store = useLogsStore();
    await store.loadCommands({ droneId: "d1" });
    server.use(http.get(url("/commands"), () => new Promise(() => {})));

    void store.loadCommands({ droneId: "d2" });

    expect(store.commands.items).toEqual([]);
    expect(store.commands.loaded).toBe(false);
  });

  it("keeps the rows while the same filter is read again (a refresh)", async () => {
    server.use(pagedCommands(["a1"], []));
    const store = useLogsStore();
    await store.loadCommands({});
    server.use(http.get(url("/commands"), () => new Promise(() => {})));

    void store.loadCommands({});

    expect(store.commands.items.map((c) => c.id)).toEqual(["a1"]);
  });

  it("reports a failed first page, and keeps what it holds", async () => {
    server.use(pagedCommands(["a1"], []));
    const store = useLogsStore();
    await store.loadCommands({});
    server.use(http.get(url("/commands"), () => failure(500)));

    await store.loadCommands({});

    expect(store.commands.failed).toBe(true);
    expect(store.commands.forbidden).toBe(false);
    expect(store.commands.items.map((c) => c.id)).toEqual(["a1"]);
  });

  it("keeps the cursor of the same filter when a refresh fails, so Load more stays", async () => {
    server.use(pagedCommands(["a1"], []));
    const store = useLogsStore();
    await store.loadCommands({});
    server.use(http.get(url("/commands"), () => failure(500)));

    await store.loadCommands({});

    expect(store.commands.cursor).toBe("page-2");
  });

  it("has no cursor when another filter fails", async () => {
    server.use(pagedCommands(["a1"], []));
    const store = useLogsStore();
    await store.loadCommands({});
    server.use(http.get(url("/commands"), () => failure(500)));

    await store.loadCommands({ type: "ARM" });

    expect(store.commands.cursor).toBeNull();
  });

  it("reports a failed next page without losing the first", async () => {
    server.use(
      http.get(url("/commands"), ({ request }) =>
        new URL(request.url).searchParams.get("cursor")
          ? failure(500)
          : HttpResponse.json({ items: [command("a1")], next_cursor: "page-2" }),
      ),
    );
    const store = useLogsStore();
    await store.loadCommands({});

    await store.moreCommands({});

    expect(store.commands.moreFailed).toBe(true);
    expect(store.commands.loadingMore).toBe(false);
    expect(store.commands.items.map((c) => c.id)).toEqual(["a1"]);
  });

  it("is forbidden, not failed, on a 403", async () => {
    server.use(http.get(url("/commands"), () => failure(403)));
    const store = useLogsStore();

    await store.loadCommands({});

    expect(store.commands.forbidden).toBe(true);
    expect(store.commands.failed).toBe(false);
  });

  it("clears an old failure as soon as the next load starts", async () => {
    server.use(http.get(url("/commands"), () => failure(500)));
    const store = useLogsStore();
    await store.loadCommands({});
    server.use(pagedCommands(["a1"], []));

    const next = store.loadCommands({ type: "ARM" });

    expect(store.commands.failed).toBe(false);
    await next;
  });

  it("drops the answer of an older filter that arrives after the newer one", async () => {
    const slow = heldFor("d2", ["late"], ["fresh"]);
    server.use(slow.handler);
    const store = useLogsStore();

    const old = store.loadCommands({ droneId: "d2" });
    await store.loadCommands({ droneId: "d1" });
    slow.release();
    await old;

    expect(store.commands.items.map((c) => c.id)).toEqual(["fresh"]);
  });

  it("does not let a failed answer of an older filter mark the newer one as failed", async () => {
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.get(url("/commands"), async ({ request }) => {
        if (new URL(request.url).searchParams.get("drone_id") === "d2") {
          await gate;
          return failure(500);
        }
        return HttpResponse.json({ items: [command("fresh")], next_cursor: null });
      }),
    );
    const store = useLogsStore();

    const old = store.loadCommands({ droneId: "d2" });
    await store.loadCommands({ droneId: "d1" });
    release();
    await old;

    expect(store.commands.failed).toBe(false);
  });

  it("ignores the late answer of an old filter's load more, which must not block the new filter's", async () => {
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.get(url("/commands"), async ({ request }) => {
        if (new URL(request.url).searchParams.get("cursor")) {
          await gate;
          return failure(500);
        }
        return HttpResponse.json({ items: [command("a1")], next_cursor: "page-2" });
      }),
    );
    const store = useLogsStore();
    await store.loadCommands({ droneId: "d1" });
    const old = store.moreCommands({ droneId: "d1" });

    await store.loadCommands({ droneId: "d2" });
    release();
    await old;

    expect(store.commands.loadingMore).toBe(false);
    expect(store.commands.moreFailed).toBe(false);
    expect(store.commands.cursor).toBe("page-2");
  });

  it("forgets everything on reset, and drops an answer that was still on its way", async () => {
    const slow = heldFor("d1", ["late"], []);
    server.use(slow.handler);
    const store = useLogsStore();
    const pending = store.loadCommands({ droneId: "d1" });

    store.reset();
    slow.release();
    await pending;

    expect(store.commands.items).toEqual([]);
    expect(store.commands.loaded).toBe(false);
  });
});

describe("logs store, mission events", () => {
  it("loads the first page with the filters as the server's query parameters", async () => {
    let seen = new URLSearchParams();
    server.use(
      http.get(url("/mission-events"), ({ request }) => {
        seen = new URL(request.url).searchParams;
        return HttpResponse.json({ items: [event(1)], next_cursor: "page-2" });
      }),
    );
    const store = useLogsStore();

    await store.loadEvents({ missionId: "m1", droneId: "d1", kind: "renamed", since: "2026-01-01T00:00:00.000Z" });

    expect(Object.fromEntries(seen)).toEqual({
      mission_id: "m1",
      drone_id: "d1",
      kind: "renamed",
      since: "2026-01-01T00:00:00.000Z",
      limit: "200",
    });
    expect(store.events.items.map((e) => e.id)).toEqual([1]);
    expect(store.events.cursor).toBe("page-2");
  });

  it("appends the next page", async () => {
    server.use(
      http.get(url("/mission-events"), ({ request }) => {
        const hasCursor = new URL(request.url).searchParams.get("cursor") !== null;
        return HttpResponse.json({ items: [event(hasCursor ? 2 : 1)], next_cursor: hasCursor ? null : "page-2" });
      }),
    );
    const store = useLogsStore();
    await store.loadEvents({});

    await store.moreEvents({});

    expect(store.events.items.map((e) => e.id)).toEqual([1, 2]);
  });

  it("is forbidden on a 403, and leaves the commands alone", async () => {
    server.use(http.get(url("/mission-events"), () => failure(403)));
    const store = useLogsStore();

    await store.loadEvents({});

    expect(store.events.forbidden).toBe(true);
    expect(store.commands.forbidden).toBe(false);
  });
});
