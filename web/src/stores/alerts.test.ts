import { createPinia, setActivePinia } from "pinia";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Alert } from "../api/types";
import { fake } from "../../tests/fake-socket";
import { fakeDb } from "../../tests/fake-db";
import { loginOk, server, url } from "../../tests/node-server";
import { alertFaketory } from "../../tests/faketories";
import { useAlertsStore } from "./alerts";
import { useAuthStore } from "./auth";
import { useFleetStore } from "./fleet";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  fake.reset();
});

const alert = (id: string, over: Partial<Alert> = {}) => alertFaketory.build({ id, ...over });

function listAlerts(items: Alert[], seen: URLSearchParams[] = []) {
  return http.get(url("/alerts"), ({ request }) => {
    seen.push(new URL(request.url).searchParams);
    return HttpResponse.json({ items, next_cursor: null });
  });
}

describe("alerts store", () => {
  it("merges alert.raised and alert.updated by id: a duplicate adds no row, an older state never wins", () => {
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));
    store.applyUpdate(alert("a1"));
    store.applyUpdate(alert("a1", { acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" }));
    store.applyUpdate(alert("a1")); // older: still unacknowledged

    expect(store.visible).toHaveLength(1);
    expect(store.visible[0]).toMatchObject({ acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" });
  });

  it("counts open alerts nobody has acknowledged as unread", () => {
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));
    store.applyUpdate(alert("a2"));
    store.applyUpdate(alert("a3"));
    expect(store.unread).toBe(3);

    store.applyUpdate(alert("a2", { acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" }));
    store.applyUpdate(alert("a3", { cleared_at: "2026-01-01T00:06:00Z" }));

    expect(store.unread).toBe(1);
  });

  it("counts the open and critical alerts, and the tray's count ignores the page's filters", () => {
    const store = useAlertsStore();
    store.applyUpdate(alert("a1", { severity: "CRITICAL" }));
    store.applyUpdate(alert("a2", { severity: "WARNING" }));
    store.applyUpdate(alert("a3", { severity: "CRITICAL", cleared_at: "2026-01-01T00:06:00Z" }));

    store.setFilter({ severity: "WARNING", droneId: "d9", openOnly: false });

    expect(store.open.map((a) => a.id).sort()).toEqual(["a1", "a2"]);
    expect(store.openCritical).toBe(1);
    expect(store.visible.map((a) => a.id)).toEqual([]); // the page's filter shows none, the tray still counts both
  });

  it("is not stale before the open alerts were read, and is stale when a later read of them fails", async () => {
    const store = useAlertsStore();
    expect(store.openLoaded).toBe(false);
    expect(store.stale).toBe(false);

    server.use(listAlerts([alert("a1")]));
    await store.load();
    expect(store.openLoaded).toBe(true);
    expect(store.stale).toBe(false);

    server.use(http.get(url("/alerts"), () => HttpResponse.json({ detail: "down" }, { status: 500 })));
    await store.refetch();
    expect(store.stale).toBe(true);
    expect(store.open).toHaveLength(1); // what we hold stays on show

    server.use(listAlerts([alert("a1")]));
    await store.refetch();
    expect(store.stale).toBe(false);
  });

  it("says there are more open alerts than held when the open read has a next page, and clears it on reset", async () => {
    server.use(http.get(url("/alerts"), () => HttpResponse.json({ items: [alert("a1")], next_cursor: "c1" })));
    const store = useAlertsStore();

    await store.load();
    expect(store.openMore).toBe(true);

    store.reset();
    expect([store.openMore, store.openLoaded, store.stale]).toEqual([false, false, false]);
  });

  it("does not take a read of one drone or severity for a read of the open alerts", async () => {
    const store = useAlertsStore();
    server.use(http.get(url("/alerts"), () => HttpResponse.json({ detail: "down" }, { status: 500 })));
    store.setFilter({ droneId: "d2" });
    await vi.waitFor(() => expect(store.loadError.failed).toBe(true));

    expect(store.openFailed).toBe(false);
    expect(store.stale).toBe(false);
  });

  it("filters by severity, drone and open only, and puts CRITICAL first within its group", () => {
    const store = useAlertsStore();
    store.applyUpdate(alert("a1", { severity: "WARNING", raised_at: "2026-01-01T00:02:00Z" }));
    store.applyUpdate(alert("a2", { severity: "CRITICAL", raised_at: "2026-01-01T00:01:00Z", drone_id: "d2" }));
    store.applyUpdate(alert("a3", { severity: "INFO", cleared_at: "2026-01-01T00:03:00Z" }));
    expect(store.visible.map((a) => a.id)).toEqual(["a2", "a1"]); // open only by default

    store.filter.openOnly = false;
    expect(store.visible.map((a) => a.id)).toEqual(["a2", "a1", "a3"]);
    store.filter.severity = "WARNING";
    expect(store.visible.map((a) => a.id)).toEqual(["a1"]);
    store.filter.severity = "ALL";
    store.filter.droneId = "d2";
    expect(store.visible.map((a) => a.id)).toEqual(["a2"]);
  });

  it("asks the API for ?open= and ?drone_id= when those filters change", async () => {
    const seen: URLSearchParams[] = [];
    server.use(listAlerts([], seen));
    const store = useAlertsStore();

    store.setFilter({ droneId: "d2" });
    await vi.waitFor(() => expect(seen).toHaveLength(1));
    store.setFilter({ openOnly: false });
    await vi.waitFor(() => expect(seen).toHaveLength(2));

    expect(seen[0]?.get("open")).toBe("true");
    expect(seen[0]?.get("drone_id")).toBe("d2");
    expect(seen[1]?.has("open")).toBe(false);
  });

  it("refetches after a socket reconnect and drops an alert that was cleared meanwhile", async () => {
    server.use(loginOk, listAlerts([alert("a1"), alert("a2")]));
    const auth = useAuthStore();
    await auth.login("a@skyhaul.dev", "pw");
    useFleetStore().startRealtime();
    fake.handlers!.onConnect();
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));
    store.applyUpdate(alert("a2"));

    server.use(listAlerts([alert("a2"), alert("a3")]));
    fake.handlers!.onConnect(); // a reconnect

    await vi.waitFor(() => expect(store.visible.map((a) => a.id).sort()).toEqual(["a2", "a3"]));
  });

  it("keeps an alert that was raised while a refetch was in flight", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      loginOk,
      http.get(url("/alerts"), async () => {
        await gate; // the server answers from a snapshot taken before "live" existed
        return HttpResponse.json({ items: [alert("a1")], next_cursor: null });
      }),
    );
    await useAuthStore().login("a@skyhaul.dev", "pw");
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));
    const refetching = store.refetch();

    store.applyUpdate(alert("live")); // alert.raised arrives while the request is in flight
    release();
    await refetching;

    expect(store.visible.map((a) => a.id).sort()).toEqual(["a1", "live"]);
  });

  it("takes alert.raised and alert.updated from the socket", async () => {
    server.use(loginOk);
    await useAuthStore().login("a@skyhaul.dev", "pw");
    useFleetStore().startRealtime();
    const store = useAlertsStore();

    fake.handlers!.onAlertRaised(alert("a1"));
    fake.handlers!.onAlertUpdated(alert("a1", { cleared_at: "2026-01-01T00:06:00Z" }));

    expect(store.byId.get("a1")?.cleared_at).toBe("2026-01-01T00:06:00Z");
  });

  it("removes rows on alert.removed, ignores unknown ids and repeats, and lets nothing bring a row back", async () => {
    server.use(loginOk, listAlerts([alert("a1"), alert("a2")]));
    await useAuthStore().login("a@skyhaul.dev", "pw");
    useFleetStore().startRealtime();
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));
    store.applyUpdate(alert("a2"));

    fake.handlers!.onAlertRemoved({ ids: ["a1", "never-held"] });
    fake.handlers!.onAlertRemoved({ ids: ["a1"] });
    fake.handlers!.onAlertUpdated(alert("a1", { cleared_at: "2026-01-01T00:06:00Z" })); // late, from the ingestor
    fake.handlers!.onAlertRaised(alert("never-held"));
    await store.load(); // an answer that still lists a1

    expect([...store.byId.keys()]).toEqual(["a2"]);
  });

  it("removes a row from the answer to its own DELETE, with no socket; a later event changes nothing", async () => {
    fakeDb.alerts.add(alert("a1"), alert("a2"));
    server.use(
      http.delete(url("/alerts/a1"), () => new HttpResponse(null, { status: 204 })),
    );
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));
    store.applyUpdate(alert("a2"));

    const result = await store.remove("a1");
    store.applyRemoved(["a1"]);
    store.applyUpdate(alert("a1"));

    expect(result).toEqual({ ok: true });
    expect([...store.byId.keys()]).toEqual(["a2"]);
    expect(store.removeError.size).toBe(0);
  });

  it("sends the confirmed filter and count, drops the matching rows and shows the next ones the server holds", async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post(url("/alerts/remove"), async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ removed: 2, capped: false });
      }),
      listAlerts([]),
    );
    const store = useAlertsStore();
    store.applyUpdate(alert("a1", { severity: "CRITICAL" }));
    store.applyUpdate(alert("a2", { severity: "CRITICAL" }));
    store.applyUpdate(alert("a3", { severity: "WARNING" }));

    const result = await store.removeMatching({ severity: "CRITICAL", open: true }, 2);
    await store.removeMatching({}, 1);

    expect(result).toEqual({ ok: true, removed: 2, capped: false });
    expect(bodies).toEqual([
      { filter: { severity: "CRITICAL", open: true }, dry_run: false, expected: 2 },
      { filter: {}, all: true, dry_run: false, expected: 1 }, // an empty filter must say all
    ]);
    expect(store.byId.size).toBe(0);
  });

  it("after a reconnect drops a cleared row the server no longer lists, but not rows older than the page", async () => {
    server.use(
      http.get(url("/alerts"), ({ request }) =>
        new URL(request.url).searchParams.get("open") === "true"
          ? HttpResponse.json({ items: [], next_cursor: null })
          : HttpResponse.json({ items: [alert("kept", { raised_at: "2026-01-01T00:05:00Z" })], next_cursor: "more" }),
      ),
    );
    const store = useAlertsStore();
    store.filter.openOnly = false;
    const cleared_at = "2026-01-01T00:20:00Z";
    store.applyUpdate(alert("removed-meanwhile", { cleared_at, raised_at: "2026-01-01T00:09:00Z" }));
    store.applyUpdate(alert("older-than-page", { cleared_at, raised_at: "2026-01-01T00:01:00Z" }));

    await store.refetch();

    expect([...store.byId.keys()].sort()).toEqual(["kept", "older-than-page"]);
  });

  it("logout clears the alerts and the filters", async () => {
    server.use(loginOk);
    const auth = useAuthStore();
    await auth.login("a@skyhaul.dev", "pw");
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));
    store.filter.severity = "INFO";

    auth.logout();

    expect(store.visible).toHaveLength(0);
    expect(store.unread).toBe(0);
    expect(store.filter.severity).toBe("ALL");
  });

  it("treats a 409 on acknowledge as quiet: no error, the first acknowledger shows", async () => {
    server.use(
      http.post(url("/alerts/a1/ack"), () => HttpResponse.json({ error: "conflict" }, { status: 409 })),
      listAlerts([alert("a1", { acknowledged_by: "u2", acknowledged_at: "2026-01-01T00:05:00Z" })]),
    );
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));

    const result = await store.ack("a1");

    expect(result).toEqual({ ok: true, already: true });
    expect(store.ackError.size).toBe(0);
    expect(store.byId.get("a1")?.acknowledged_by).toBe("u2");
  });

  it("offers more when the first page has a cursor, and loadMore adds the next page with that cursor", async () => {
    const seen: URLSearchParams[] = [];
    server.use(
      http.get(url("/alerts"), ({ request }) => {
        const query = new URL(request.url).searchParams;
        seen.push(query);
        return query.get("cursor")
          ? HttpResponse.json({ items: [alert("a2")], next_cursor: null })
          : HttpResponse.json({ items: [alert("a1")], next_cursor: "c1" });
      }),
    );
    const store = useAlertsStore();
    await store.load();
    expect(store.hasMore).toBe(true);

    await store.loadMore();

    expect(seen[1]?.get("cursor")).toBe("c1");
    expect(seen[1]?.get("open")).toBe("true");
    expect([...store.byId.keys()].sort()).toEqual(["a1", "a2"]);
    expect(store.hasMore).toBe(false);
  });

  it("forgets the cursor when the filters change, until the new filters have answered", async () => {
    server.use(
      http.get(url("/alerts"), () => HttpResponse.json({ items: [alert("a1")], next_cursor: "c1" })),
    );
    const store = useAlertsStore();
    await store.load();

    store.filter.severity = "CRITICAL";

    expect(store.hasMore).toBe(false);
  });

  it("keeps the cursor and says so when loading more fails", async () => {
    let calls = 0;
    server.use(
      http.get(url("/alerts"), () =>
        ++calls === 1
          ? HttpResponse.json({ items: [alert("a1")], next_cursor: "c1" })
          : HttpResponse.json({ error: "internal_error" }, { status: 500 }),
      ),
    );
    const store = useAlertsStore();
    await store.load();

    await store.loadMore();

    expect(store.paging.failed).toBe(true);
    expect(store.hasMore).toBe(true);
    expect(store.paging.loading).toBe(false);
  });

  it("logout forgets the cursor", async () => {
    server.use(http.get(url("/alerts"), () => HttpResponse.json({ items: [alert("a1")], next_cursor: "c1" })));
    const store = useAlertsStore();
    await store.load();

    store.reset();

    expect(store.hasMore).toBe(false);
  });

  it("a failed load more sets its own flag and leaves the table's error alone", async () => {
    let calls = 0;
    server.use(
      http.get(url("/alerts"), () =>
        ++calls === 1
          ? HttpResponse.json({ items: [alert("a1")], next_cursor: "c1" })
          : HttpResponse.json({ error: "internal_error" }, { status: 500 }),
      ),
    );
    const store = useAlertsStore();
    await store.load();

    await store.loadMore();

    expect(store.paging.failed).toBe(true);
    expect(store.loadError.failed).toBe(false);
  });

  it("a refetch keeps the deeper cursor while the filters are unchanged", async () => {
    const seen: (string | null)[] = [];
    server.use(
      http.get(url("/alerts"), ({ request }) => {
        const cursor = new URL(request.url).searchParams.get("cursor");
        seen.push(cursor);
        if (cursor === "c1") return HttpResponse.json({ items: [alert("a2")], next_cursor: "c2" });
        if (cursor === "c2") return HttpResponse.json({ items: [alert("a3")], next_cursor: null });
        return HttpResponse.json({ items: [alert("a1")], next_cursor: "c1" });
      }),
    );
    const store = useAlertsStore();
    await store.load();
    await store.loadMore();

    await store.refetch();
    await store.loadMore();

    expect(seen.filter((cursor) => cursor !== null)).toEqual(["c1", "c2"]);
    expect([...store.byId.keys()].sort()).toEqual(["a1", "a2", "a3"]);
  });

  it("a refetch that finishes while load more is on its way does not undo the cursor load more sets", async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.get(url("/alerts"), async ({ request }) => {
        if (new URL(request.url).searchParams.get("cursor") === "c1") {
          await gate;
          return HttpResponse.json({ items: [alert("a2")], next_cursor: "c2" });
        }
        return HttpResponse.json({ items: [alert("a1")], next_cursor: "c1" });
      }),
    );
    const store = useAlertsStore();
    await store.load();
    const more = store.loadMore();

    await store.refetch();
    release();
    await more;

    expect(store.paging.cursor).toBe("c2");
  });

  it("reads a 429 on acknowledge and on remove as rate limited, with the wait", async () => {
    server.use(
      http.post(url("/alerts/a1/ack"), () => HttpResponse.json({ error: "rate_limited" }, { status: 429, headers: { "Retry-After": "7" } })),
      http.delete(url("/alerts/a1"), () => HttpResponse.json({ error: "rate_limited" }, { status: 429, headers: { "Retry-After": "12" } })),
    );
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));

    const acked = await store.ack("a1");
    const removed = await store.remove("a1");

    expect(acked).toMatchObject({ ok: false, rateLimited: true, retryAfterS: 7, message: "Too many requests, wait 7 s" });
    expect(removed).toMatchObject({ ok: false, rateLimited: true, retryAfterS: 12, message: "Too many requests, wait 12 s" });
  });

  it("says to try again shortly on a 429 without Retry-After", async () => {
    server.use(http.delete(url("/alerts/a1"), () => HttpResponse.json({ error: "rate_limited" }, { status: 429 })));
    const store = useAlertsStore();
    store.applyUpdate(alert("a1"));

    const removed = await store.remove("a1");

    expect(removed).toMatchObject({ rateLimited: true, message: "Too many requests, try again shortly" });
  });
});
