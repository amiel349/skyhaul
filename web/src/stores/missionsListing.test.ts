// The Missions page's own listing in the missions store (loadAll, loadMore). Kept apart from the store's
// main test file so the two can change independently.
import { createPinia, setActivePinia } from "pinia";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiError } from "../api/types";
import { fake } from "../../tests/fake-socket";
import { missionFaketory } from "../../tests/faketories";
import { server, url } from "../../tests/node-server";
import { useMissionsStore } from "./missions";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  fake.reset();
});

const failure = () =>
  HttpResponse.json<ApiError>(
    { error: "internal_error", detail: "Error", request_id: "00000000-0000-4000-8000-0000000000f3" },
    { status: 500 },
  );

const paged = (first: string[], second: string[]) =>
  http.get(url("/missions"), ({ request }) => {
    const hasCursor = new URL(request.url).searchParams.get("cursor") !== null;
    return HttpResponse.json({
      items: (hasCursor ? second : first).map((id) => missionFaketory.build({ id, drone_id: "d1" })),
      next_cursor: hasCursor ? null : "page-2",
    });
  });

describe("missions store listing", () => {
  it("loads the first page and keeps the cursor of the next one", async () => {
    server.use(paged(["a1"], ["a2"]));
    const store = useMissionsStore();

    await store.loadAll();

    expect([...store.byId.keys()]).toEqual(["a1"]);
    expect(store.listing.cursor).toBe("page-2");
  });

  it("adds the next page by id and ends when there is no cursor", async () => {
    server.use(paged(["a1"], ["a2"]));
    const store = useMissionsStore();
    await store.loadAll();

    await store.loadMore();

    expect([...store.byId.keys()].sort()).toEqual(["a1", "a2"]);
    expect(store.listing.cursor).toBeNull();
  });

  it("does not use a cursor that belongs to another filter", async () => {
    server.use(paged(["a1"], ["a2"]));
    const store = useMissionsStore();
    await store.loadAll({ state: "ACTIVE" });

    await store.loadMore({ state: "COMPLETED" });

    expect([...store.byId.keys()]).toEqual(["a1"]);
  });

  it("reports a failed next page and keeps what it holds", async () => {
    server.use(
      http.get(url("/missions"), ({ request }) =>
        new URL(request.url).searchParams.get("cursor")
          ? failure()
          : HttpResponse.json({ items: [missionFaketory.build({ id: "a1" })], next_cursor: "page-2" }),
      ),
    );
    const store = useMissionsStore();
    await store.loadAll();

    await store.loadMore();

    expect(store.listing.moreFailed).toBe(true);
    expect(store.byId.has("a1")).toBe(true);
  });

  it("reports a failed first page", async () => {
    server.use(http.get(url("/missions"), () => failure()));
    const store = useMissionsStore();

    await store.loadAll();

    expect(store.listing.failed).toBe(true);
  });

  it("does not bring back a removed mission", async () => {
    server.use(paged(["a1"], []));
    const store = useMissionsStore();
    store.applyRemoved("a1");

    await store.loadAll();

    expect(store.byId.has("a1")).toBe(false);
  });

  it("leaves the panel's filter and loaded flag alone", async () => {
    server.use(paged(["a1"], []));
    const store = useMissionsStore();

    await store.loadAll({ state: "ACTIVE" });

    expect(store.status.loaded).toBe(false);
    expect(store.filter).toMatchObject({ state: "ALL", droneId: "" });
  });

  it("clears an old failure as soon as the next load starts", async () => {
    server.use(http.get(url("/missions"), () => failure()));
    const store = useMissionsStore();
    await store.loadAll();
    server.use(paged(["a1"], []));

    const next = store.loadAll({ state: "ACTIVE" });

    expect(store.listing.failed).toBe(false);
    await next;
  });

  it("ignores the late answer of an old filter's load more, which must not block the new filter's", async () => {
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.get(url("/missions"), async ({ request }) => {
        const query = new URL(request.url).searchParams;
        if (query.get("cursor")) {
          await gate;
          return HttpResponse.json({ items: [missionFaketory.build({ id: "late", drone_id: "d1" })], next_cursor: null });
        }
        return HttpResponse.json({ items: [missionFaketory.build({ id: "a1" })], next_cursor: "page-2" });
      }),
    );
    const store = useMissionsStore();
    await store.loadAll({ state: "ACTIVE" });
    const old = store.loadMore({ state: "ACTIVE" });

    await store.loadAll({ state: "COMPLETED" });
    release();
    await old;

    expect(store.listing.loading).toBe(false);
    expect(store.listing.cursor).toBe("page-2");
  });

  it("does not report an old filter's failed load more on the new filter", async () => {
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.get(url("/missions"), async ({ request }) => {
        if (new URL(request.url).searchParams.get("cursor")) {
          await gate;
          return failure();
        }
        return HttpResponse.json({ items: [missionFaketory.build({ id: "a1" })], next_cursor: "page-2" });
      }),
    );
    const store = useMissionsStore();
    await store.loadAll({ state: "ACTIVE" });
    const old = store.loadMore({ state: "ACTIVE" });

    await store.loadAll({ state: "COMPLETED" });
    release();
    await old;

    expect(store.listing.moreFailed).toBe(false);
  });
});

describe("missions store refetch of the listing", () => {
  it("reads the page's listing again with its last filter, and drops a mission removed meanwhile", async () => {
    const store = useMissionsStore();
    const everything = (ids: string[]) =>
      http.get(url("/missions"), () =>
        HttpResponse.json({ items: ids.map((id) => missionFaketory.build({ id, drone_id: "d1" })), next_cursor: null }),
      );
    server.use(everything(["a1", "a2"]));
    await store.loadAll({ droneId: "d1" });
    server.use(everything(["a2"]));

    await store.refetch();

    expect([...store.byId.keys()]).toEqual(["a2"]);
    expect(store.listing.query).toEqual({ droneId: "d1" });
  });

  it("keeps a held row below the last row of a page that has more to come", async () => {
    const store = useMissionsStore();
    server.use(paged(["a1"], []));
    await store.loadAll();
    store.applyUpdate(missionFaketory.build({ id: "old", created_at: "2025-01-01T00:00:00Z" }));
    server.use(
      http.get(url("/missions"), () =>
        HttpResponse.json({ items: [missionFaketory.build({ id: "a1" })], next_cursor: "page-2" }),
      ),
    );

    await store.refetch();

    expect(store.byId.has("old")).toBe(true);
  });

  it("moves a mission that ended meanwhile to its final state", async () => {
    const store = useMissionsStore();
    server.use(http.get(url("/missions"), () => HttpResponse.json({ items: [missionFaketory.build({ id: "a1", state: "ACTIVE" })], next_cursor: null })));
    await store.loadAll();
    server.use(http.get(url("/missions"), () => HttpResponse.json({ items: [missionFaketory.build({ id: "a1", state: "ABORTED" })], next_cursor: null })));

    await store.refetch();

    expect(store.byId.get("a1")?.state).toBe("ABORTED");
  });

  it("does nothing before any list was loaded", async () => {
    let asked = 0;
    server.use(http.get(url("/missions"), () => (asked += 1, HttpResponse.json({ items: [], next_cursor: null }))));
    const store = useMissionsStore();

    await store.refetch();

    expect(asked).toBe(0);
  });
});
