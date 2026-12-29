import { createPinia, setActivePinia } from "pinia";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiError } from "../api/types";
import { fake } from "../../tests/fake-socket";
import { liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { server, url } from "../../tests/node-server";
import { useSelectionStore } from "./selection";
import { useFleetStore } from "./fleet";
import { REPLACE_WAIT_MS, useMissionsStore } from "./missions";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  fake.reset();
});

const WAYPOINTS = missionFaketory.waypoints(1);
const ID = missionFaketory.build().id;

const refusal = (status: number, error: string) =>
  HttpResponse.json<ApiError>({ error, detail: "Server detail", request_id: ID }, { status });

describe("missions store", () => {
  it("does not apply an earlier mission read error to the current detail", async () => {
    const store = useMissionsStore();
    let release = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.get(url("/missions/old"), async () => {
        await gate;
        return refusal(404, "not_found");
      }),
      http.get(url(`/missions/${ID}`), () => HttpResponse.json(missionFaketory.build())),
      http.get(url("/missions/:id/events"), () => HttpResponse.json({ items: [], next_cursor: null })),
    );

    const old = store.open("old");
    await store.open(ID);
    release();
    await old;

    expect(store.openId).toBe(ID);
    expect(store.openError).toBeNull();
  });

  it("keeps history open with no aircraft selected when its owner has left the fleet", async () => {
    const store = useMissionsStore();
    const history = missionFaketory.build({ state: "COMPLETED", drone_id: "retired" });
    server.use(
      http.get(url(`/missions/${ID}`), () => HttpResponse.json(history)),
      http.get(url(`/missions/${ID}/events`), () => HttpResponse.json({ items: [], next_cursor: null })),
    );
    store.applyEvent(history);
    useSelectionStore().select("d5");

    await store.open(ID);

    expect(useSelectionStore().selectedId).toBeNull();
    expect(store.openId).toBe(ID);
    expect(store.byId.get(ID)).toEqual(history);
  });

  it("merges by id in any order: an older state or progress never wins and nothing is doubled", async () => {
    const store = useMissionsStore();
    server.use(
      http.post(url("/missions"), () => {
        // The event is processed while the request is still being answered.
        store.applyEvent(missionFaketory.build({ state: "ACTIVE", progress_pct: 50, waypoint_index: 1 }));
        return HttpResponse.json(
          { mission: missionFaketory.build({ state: "DISPATCHING" }), commands: [] },
          { status: 201 },
        );
      }),
    );

    await store.create("d1", WAYPOINTS, true);
    store.applyEvent(missionFaketory.build({ state: "ACTIVE", progress_pct: 0 }));

    expect(store.visible).toHaveLength(1);
    expect(store.byId.get(ID)).toMatchObject({ state: "ACTIVE", progress_pct: 50 });

    store.applyEvent(missionFaketory.build({ state: "COMPLETED", progress_pct: 100 }));
    store.applyEvent(missionFaketory.build({ state: "ABORTED", progress_pct: 100 }));

    expect(store.byId.get(ID)?.state).toBe("COMPLETED");
  });

  it("reuses the Idempotency-Key on a retry, and takes a new one once the server answered", async () => {
    const keys: (string | null)[] = [];
    const answers = [
      () => HttpResponse.error(),
      () => refusal(503, "command_not_sent"),
      () => HttpResponse.json({ mission: missionFaketory.build(), commands: [] }, { status: 201 }),
    ];
    server.use(
      http.post(url("/missions"), ({ request }) => {
        keys.push(request.headers.get("Idempotency-Key"));
        return answers[keys.length - 1]?.();
      }),
      http.get(url("/missions"), () =>
        HttpResponse.json({
          items: [missionFaketory.build({ state: "FAILED", failure_reason: "command_not_sent" })],
          next_cursor: null,
        }),
      ),
    );
    const store = useMissionsStore();

    await store.create("d1", WAYPOINTS, true);
    const second = await store.create("d1", WAYPOINTS, true);

    expect(second).toMatchObject({ ok: false, message: "Could not reach the drone link, try again" });
    // The mission shown is the server's.
    expect(store.byId.get(ID)?.state).toBe("FAILED");

    await store.create("d1", WAYPOINTS, true);

    expect(keys[0]).toMatch(/^[A-Za-z0-9_-]{1,64}$/);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it("sends one request for two saves or two launches at once", async () => {
    let creates = 0;
    let starts = 0;
    server.use(
      http.post(url("/missions"), () => {
        creates += 1;
        return HttpResponse.json({ mission: missionFaketory.build(), commands: [] }, { status: 201 });
      }),
      http.post(url(`/missions/${ID}/start`), () => {
        starts += 1;
        return HttpResponse.json(
          { mission: missionFaketory.build({ state: "DISPATCHING" }), commands: [] },
          { status: 202 },
        );
      }),
    );
    const store = useMissionsStore();

    await Promise.all([store.create("d1", WAYPOINTS, false), store.create("d1", WAYPOINTS, false)]);
    await Promise.all([store.act(ID, "start"), store.act(ID, "start")]);

    expect([creates, starts]).toEqual([1, 1]);
  });
});

describe("missions store naming and removal", () => {
  it("sends the name on create only when there is one", async () => {
    const bodies: unknown[] = [];
    server.use(
      http.post(url("/missions"), async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ mission: missionFaketory.build(), commands: [] }, { status: 201 });
      }),
    );
    const store = useMissionsStore();

    await store.create("d1", WAYPOINTS, false, "Harbour run");
    await store.create("d1", WAYPOINTS, false, null);

    expect(bodies).toEqual([
      { drone_id: "d1", waypoints: WAYPOINTS, start: false, name: "Harbour run" },
      { drone_id: "d1", waypoints: WAYPOINTS, start: false },
    ]);
  });

  it("renames a mission, keeping its newer progress, and clears the name with null", async () => {
    server.use(
      http.patch(url(`/missions/${ID}`), async ({ request }) => {
        const { name } = (await request.json()) as { name: string | null };
        return HttpResponse.json(missionFaketory.build({ state: "ACTIVE", progress_pct: 10, name }));
      }),
    );
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build({ state: "ACTIVE", progress_pct: 50 }));

    const renamed = await store.rename(ID, "Harbour run");

    expect(renamed).toEqual({ ok: true });
    expect(store.byId.get(ID)).toMatchObject({ name: "Harbour run", progress_pct: 50 });

    await store.rename(ID, null);

    expect(store.byId.get(ID)?.name).toBeNull();
  });

  it("returns the server's field messages when a rename is refused with 422", async () => {
    server.use(
      http.patch(url(`/missions/${ID}`), () =>
        HttpResponse.json<ApiError>(
          { error: "validation_failed", detail: "Invalid", fields: { name: ["Too long"] }, request_id: ID },
          { status: 422 },
        ),
      ),
    );
    const store = useMissionsStore();

    const result = await store.rename(ID, "x");

    expect(result).toMatchObject({ ok: false, fields: { name: ["Too long"] } });
  });

  it("removes a mission after the server agrees, and ignores a later update for it", async () => {
    server.use(http.delete(url(`/missions/${ID}`), () => new HttpResponse(null, { status: 204 })));
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build());

    const result = await store.remove(ID);
    store.applyEvent(missionFaketory.build({ name: "late" }));

    expect(result).toEqual({ ok: true });
    expect(store.byId.has(ID)).toBe(false);
  });

  it("removes the mission on mission.removed and ignores a mission.updated that arrives after it", () => {
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build());

    store.applyRemoved(ID);
    store.applyRemoved(ID);
    store.applyEvent(missionFaketory.build({ name: "late" }));

    expect(store.byId.has(ID)).toBe(false);
  });

  it("takes a 404 on delete as already gone", async () => {
    server.use(http.delete(url(`/missions/${ID}`), () => refusal(404, "not_found")));
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build());

    const result = await store.remove(ID);

    expect(result).toEqual({ ok: true });
    expect(store.byId.has(ID)).toBe(false);
  });

  it("keeps a live mission and says to abort it first on a 409", async () => {
    server.use(
      http.delete(url(`/missions/${ID}`), () => refusal(409, "mission_live")),
      http.get(url(`/missions/${ID}`), () => HttpResponse.json(missionFaketory.build({ state: "ACTIVE" }))),
    );
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build({ state: "COMPLETED" }));

    const result = await store.remove(ID);

    expect(result).toEqual({ ok: false, message: "The mission is live. Abort it first" });
    expect(store.byId.has(ID)).toBe(true);
    expect(store.removeError.get(ID)).toBe("The mission is live. Abort it first");
  });
});

describe("missions store replacing the live mission", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  const OLD = "00000000-0000-4000-8000-0000000000a1";
  const PLAN = "00000000-0000-4000-8000-0000000000a2";
  const old = (over = {}) => missionFaketory.build({ id: OLD, state: "ACTIVE", name: "Harbour run", ...over });
  const plan = (over = {}) => missionFaketory.build({ id: PLAN, state: "PLANNED", ...over });

  /** Answers the three writes; returns the calls the API received, in order. */
  function serve(options: { abort?: number; start?: number } = {}) {
    const calls: string[] = [];
    server.use(
      http.post(url("/missions"), () => {
        calls.push("create");
        return HttpResponse.json({ mission: plan(), commands: [] }, { status: 201 });
      }),
      http.post(url(`/missions/${OLD}/abort`), () => {
        calls.push("abort");
        if (options.abort) return refusal(options.abort, "command_not_sent");
        return HttpResponse.json({ mission: old(), commands: [] }, { status: 202 });
      }),
      http.post(url(`/missions/${PLAN}/start`), () => {
        calls.push("start");
        if (options.start) return refusal(options.start, "command_not_sent");
        return HttpResponse.json({ mission: plan({ state: "DISPATCHING" }), commands: [] }, { status: 202 });
      }),
      http.get(url(`/missions/${PLAN}`), () => HttpResponse.json(plan())),
      http.get(url(`/missions/${PLAN}/events`), () => HttpResponse.json({ items: [], next_cursor: null })),
    );
    return calls;
  }

  function setup(flightState: "FLYING" | "LANDED" = "FLYING") {
    const store = useMissionsStore();
    store.applyUpdate(old());
    const fleet = useFleetStore();
    const setFlight = (state: "FLYING" | "LANDED") =>
      fleet.drones.set("d1", { id: "d1", name: "Alpha", state: liveStateFaketory.build({ flight_state: state }) });
    setFlight(flightState);
    return { store, setFlight };
  }

  it("saves the plan first, then aborts the live mission with RETURN_HOME, then waits", async () => {
    const calls = serve();
    const { store } = setup();

    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    expect(calls).toEqual(["create", "abort"]);
    expect(store.waiting.has(PLAN)).toBe(true);
    expect(store.byId.get(PLAN)?.state).toBe("PLANNED");
  });

  it("launches the plan once the old mission is ABORTED and the drone has landed, not before", async () => {
    const calls = serve();
    const { store, setFlight } = setup();
    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    store.applyEvent(old({ state: "ABORTED" }));
    expect(calls).toEqual(["create", "abort"]);

    setFlight("LANDED");
    store.checkWaiting("d1");
    await vi.waitFor(() => expect(calls).toEqual(["create", "abort", "start"]));

    expect(store.waiting.has(PLAN)).toBe(false);
  });

  it("does not launch while the drone is still flying even though the old mission ended", async () => {
    const calls = serve();
    const { store } = setup("FLYING");
    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    store.applyEvent(old({ state: "ABORTED" }));

    expect(calls).toEqual(["create", "abort"]);
    expect(store.waiting.has(PLAN)).toBe(true);
  });

  it("stops waiting on request: the plan stays planned and is not launched when the drone lands", async () => {
    const calls = serve();
    const { store, setFlight } = setup();
    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    store.stopWaiting(PLAN);
    store.applyEvent(old({ state: "ABORTED" }));
    setFlight("LANDED");
    store.checkWaiting("d1");

    expect(store.waiting.has(PLAN)).toBe(false);
    expect(store.byId.get(PLAN)?.state).toBe("PLANNED");
    expect(calls).toEqual(["create", "abort"]);
  });

  it("stops waiting when the plan is launched by hand", async () => {
    serve();
    const { store } = setup();
    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    await store.act(PLAN, "start");

    expect(store.waiting.has(PLAN)).toBe(false);
  });

  it("names the abort step when it fails, and leaves the plan PLANNED and not waiting", async () => {
    const calls = serve({ abort: 503 });
    const { store } = setup();

    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    expect(calls).toEqual(["create", "abort"]);
    expect(store.waiting.has(PLAN)).toBe(false);
    expect(store.byId.get(PLAN)?.state).toBe("PLANNED");
    expect(store.actionError.get(PLAN)).toMatch(/^Step 2 failed: could not abort "Harbour run"/);
    expect(store.actionError.get(PLAN)).toMatch(/saved as PLANNED/);
  });

  it("names the launch step when it fails, and leaves the plan PLANNED", async () => {
    serve({ start: 503 });
    const { store, setFlight } = setup();
    await store.replaceLive("d1", OLD, WAYPOINTS, null);
    setFlight("LANDED");

    store.applyEvent(old({ state: "ABORTED" }));

    await vi.waitFor(() =>
      expect(store.actionError.get(PLAN)).toMatch(/^Step 4 failed: could not launch the new plan/),
    );
    expect(store.byId.get(PLAN)?.state).toBe("PLANNED");
  });

  it("launches the plan at once, without an abort, when the confirmed mission ended while the question was open", async () => {
    const calls = serve();
    const { store } = setup("LANDED");
    store.applyEvent(old({ state: "COMPLETED" })); // ended by itself after the person was asked

    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    await vi.waitFor(() => expect(calls).toEqual(["create", "start"]));
    expect(store.waiting.has(PLAN)).toBe(false);
    expect(store.actionError.has(PLAN)).toBe(false);
  });

  it("waits without an abort when the confirmed mission ended but the drone is still flying, then launches once after landing", async () => {
    const calls = serve();
    const { store, setFlight } = setup("FLYING");
    store.applyEvent(old({ state: "COMPLETED" }));

    await store.replaceLive("d1", OLD, WAYPOINTS, null);
    expect(calls).toEqual(["create"]);
    expect(store.waiting.has(PLAN)).toBe(true);

    setFlight("LANDED");
    store.checkWaiting("d1");
    store.checkWaiting("d1");
    await vi.waitFor(() => expect(calls).toEqual(["create", "start"]));
    expect(store.waiting.has(PLAN)).toBe(false);
  });

  it("aborts nothing and says why when another mission went live instead of the confirmed one", async () => {
    const calls = serve();
    const { store } = setup();
    store.applyEvent(old({ state: "COMPLETED" }));
    store.applyUpdate(missionFaketory.build({ id: "00000000-0000-4000-8000-0000000000a3", state: "ACTIVE", name: "Night patrol" }));

    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    expect(calls).toEqual(["create"]);
    expect(store.waiting.has(PLAN)).toBe(false);
    expect(store.byId.get(PLAN)?.state).toBe("PLANNED");
    expect(store.actionError.get(PLAN)).toBe(
      '"Night patrol" went live on this drone meanwhile, so nothing was aborted and the new plan was not launched. It is saved as PLANNED; launch it when that mission has ended.',
    );
  });

  it("does not abort anything when the plan cannot be saved", async () => {
    const calls: string[] = [];
    server.use(
      http.post(url("/missions"), () => {
        calls.push("create");
        return refusal(422, "validation_failed");
      }),
      http.post(url(`/missions/${OLD}/abort`), () => {
        calls.push("abort");
        return HttpResponse.json({ mission: old(), commands: [] }, { status: 202 });
      }),
    );
    const { store } = setup();

    const result = await store.replaceLive("d1", OLD, WAYPOINTS, null);

    expect(result).toMatchObject({ ok: false });
    expect(calls).toEqual(["create"]);
  });

  it("stops waiting after 10 minutes and says so", async () => {
    serve();
    // Only the timers the store uses; the fake API needs the real ones.
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { store } = setup();
    await store.replaceLive("d1", OLD, WAYPOINTS, null);

    vi.advanceTimersByTime(REPLACE_WAIT_MS);

    expect(store.waiting.has(PLAN)).toBe(false);
    expect(store.actionError.get(PLAN)).toMatch(/^Stopped waiting after 10 minutes/);
  });
});

describe("missions store review gaps", () => {
  const OLD = "00000000-0000-4000-8000-0000000000a1";
  const PLAN = "00000000-0000-4000-8000-0000000000a2";
  const old = (over = {}) => missionFaketory.build({ id: OLD, state: "ACTIVE", name: "Harbour run", ...over });
  const plan = (over = {}) => missionFaketory.build({ id: PLAN, state: "PLANNED", ...over });

  /** Answers the writes; returns the calls in order. `abort` overrides the answer to the abort. */
  function serve(abort?: () => Response) {
    const calls: string[] = [];
    server.use(
      http.post(url("/missions"), () => {
        calls.push("create");
        return HttpResponse.json({ mission: plan(), commands: [] }, { status: 201 });
      }),
      http.post(url(`/missions/${OLD}/abort`), () => {
        calls.push("abort");
        return abort?.() ?? HttpResponse.json({ mission: old(), commands: [] }, { status: 202 });
      }),
      http.post(url(`/missions/${PLAN}/start`), async () => {
        calls.push("start");
        await new Promise((resolve) => setTimeout(resolve, 20));
        return HttpResponse.json({ mission: plan({ state: "DISPATCHING" }), commands: [] }, { status: 202 });
      }),
      http.get(url(`/missions/${PLAN}`), () => HttpResponse.json(plan())),
      http.get(url(`/missions/${PLAN}/events`), () => HttpResponse.json({ items: [], next_cursor: null })),
    );
    return calls;
  }

  async function waitingStore(flight: "FLYING" | "LANDED" = "FLYING") {
    const store = useMissionsStore();
    store.applyUpdate(old());
    const fleet = useFleetStore();
    const setFlight = (state: "FLYING" | "LANDED") =>
      fleet.drones.set("d1", { id: "d1", name: "Alpha", state: liveStateFaketory.build({ flight_state: state }) });
    setFlight(flight);
    await store.replaceLive("d1", OLD, WAYPOINTS, null);
    return { store, setFlight };
  }

  it("sends no start when the drone lands while the delete of the waiting plan is in flight", async () => {
    const calls = serve();
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(
      http.delete(url(`/missions/${PLAN}`), async () => {
        await gate;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const { store, setFlight } = await waitingStore();
    const removal = store.remove(PLAN);
    setFlight("LANDED");

    store.applyEvent(old({ state: "ABORTED" }));
    release();
    await removal;
    // A start request would reach the server a few ms later; give it the time to show up.
    await new Promise((resolve) => setTimeout(resolve, 60));

    expect(calls).toEqual(["create", "abort"]);
  });

  it("does not resume the wait when the delete of a waiting plan fails, and keeps the plan PLANNED", async () => {
    const calls = serve();
    server.use(http.delete(url(`/missions/${PLAN}`), () => refusal(403, "forbidden")));
    const { store, setFlight } = await waitingStore();

    await store.remove(PLAN);
    setFlight("LANDED");
    store.applyEvent(old({ state: "ABORTED" }));

    expect(calls).toEqual(["create", "abort"]);
    expect(store.waiting.has(PLAN)).toBe(false);
    expect(store.byId.get(PLAN)?.state).toBe("PLANNED");
    expect(store.removeError.get(PLAN)).toBe("Not allowed");
  });

  it.each(["COMPLETED", "FAILED", "CANCELLED"] as const)(
    "launches the plan when the old mission ends as %s and the drone has landed",
    async (state) => {
      const calls = serve();
      const { store, setFlight } = await waitingStore();
      setFlight("LANDED");

      store.applyEvent(old({ state }));

      await vi.waitFor(() => expect(calls).toEqual(["create", "abort", "start"]));
    },
  );

  it("launches the plan when the old mission was removed by someone else and the drone has landed", async () => {
    const calls = serve();
    const { store, setFlight } = await waitingStore();
    setFlight("LANDED");

    store.applyRemoved(OLD);

    await vi.waitFor(() => expect(calls).toEqual(["create", "abort", "start"]));
  });

  it("launches once when the dispatcher clicks Launch while the automatic launch runs", async () => {
    const calls = serve();
    const { store, setFlight } = await waitingStore();
    setFlight("LANDED");

    store.applyEvent(old({ state: "ABORTED" }));
    await store.act(PLAN, "start");

    await vi.waitFor(() => expect(store.byId.get(PLAN)?.state).toBe("DISPATCHING"));
    expect(calls.filter((call) => call === "start")).toHaveLength(1);
  });

  it("launches the plan after a reload shows the old mission ended", async () => {
    const calls = serve();
    const { store, setFlight } = await waitingStore();
    setFlight("LANDED");
    server.use(
      http.get(url("/missions"), () =>
        HttpResponse.json({ items: [old({ state: "ABORTED" }), plan()], next_cursor: null }),
      ),
    );

    await store.load();

    await vi.waitFor(() => expect(calls).toEqual(["create", "abort", "start"]));
  });

  it("launches the plan after a reconnect refetch shows the old mission ended", async () => {
    const calls = serve();
    const { store, setFlight } = await waitingStore();
    setFlight("LANDED");
    server.use(http.get(url("/missions"), () => HttpResponse.json({ items: [old(), plan()], next_cursor: null })));
    await store.load();
    server.use(
      http.get(url("/missions"), () =>
        HttpResponse.json({ items: [old({ state: "COMPLETED" }), plan()], next_cursor: null }),
      ),
    );

    await store.refetch();

    await vi.waitFor(() => expect(calls).toEqual(["create", "abort", "start"]));
  });

  it("reads the old mission again when the abort is refused with 409, and carries on if it has ended", async () => {
    const calls = serve(() => refusal(409, "mission_live"));
    server.use(http.get(url(`/missions/${OLD}`), () => HttpResponse.json(old({ state: "COMPLETED" }))));

    const { store } = await waitingStore();

    expect(store.actionError.get(PLAN)).toBeUndefined();
    expect(store.waiting.has(PLAN)).toBe(true);
    expect(calls).toEqual(["create", "abort"]);
  });

  it("still reports the abort step when the old mission is still live after the 409", async () => {
    serve(() => refusal(409, "mission_live"));
    server.use(http.get(url(`/missions/${OLD}`), () => HttpResponse.json(old())));

    const { store } = await waitingStore();

    expect(store.actionError.get(PLAN)).toMatch(/^Step 2 failed/);
  });

  it("ignores a late update that still has the old name after our rename", async () => {
    server.use(
      http.patch(url(`/missions/${ID}`), () => HttpResponse.json(missionFaketory.build({ name: "New" }))),
    );
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build({ name: "Old" }));
    await store.rename(ID, "New");

    store.applyEvent(missionFaketory.build({ name: "Old" }));

    expect(store.byId.get(ID)?.name).toBe("New");
  });

  it("accepts another dispatcher's different name after our rename", async () => {
    server.use(
      http.patch(url(`/missions/${ID}`), () => HttpResponse.json(missionFaketory.build({ name: "New" }))),
    );
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build({ name: "Old" }));
    await store.rename(ID, "New");

    store.applyEvent(missionFaketory.build({ name: "Theirs" }));
    store.applyEvent(missionFaketory.build({ name: "Old" }));

    expect(store.byId.get(ID)?.name).toBe("Old");
  });

  it("keeps the mission and says not allowed when a rename is refused with 403", async () => {
    server.use(http.patch(url(`/missions/${ID}`), () => refusal(403, "forbidden")));
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build({ name: "Old" }));

    const result = await store.rename(ID, "New");

    expect(result).toEqual({ ok: false, message: "Not allowed" });
    expect(store.byId.get(ID)?.name).toBe("Old");
  });

  it("keeps the mission and says not allowed when a delete is refused with 403", async () => {
    server.use(http.delete(url(`/missions/${ID}`), () => refusal(403, "forbidden")));
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build());

    const result = await store.remove(ID);

    expect(result).toEqual({ ok: false, message: "Not allowed" });
    expect(store.byId.has(ID)).toBe(true);
    expect(store.removeError.get(ID)).toBe("Not allowed");
  });

  it("forgets the tombstones on reset, so a removed id can be held again", () => {
    const store = useMissionsStore();
    store.applyRemoved(ID);

    store.reset();
    store.applyUpdate(missionFaketory.build());

    expect(store.byId.has(ID)).toBe(true);
  });

  it("drops the waiting plans on reset", async () => {
    serve();
    const { store } = await waitingStore();

    store.reset();

    expect(store.waiting.size).toBe(0);
  });

  it("does not ask the server to delete a mission it holds as live", async () => {
    let asked = false;
    server.use(
      http.delete(url(`/missions/${ID}`), () => {
        asked = true;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build({ state: "ACTIVE" }));

    const result = await store.remove(ID);

    expect(result).toEqual({ ok: false, message: "The mission is live. Abort it first" });
    expect(asked).toBe(false);
    expect(store.byId.has(ID)).toBe(true);
    expect(store.removeError.get(ID)).toBe("The mission is live. Abort it first");
  });

  it("ends the wait of a plan that is removed", async () => {
    server.use(http.delete(url(`/missions/${ID}`), () => new HttpResponse(null, { status: 204 })));
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build({ state: "PLANNED" }));
    store.waiting.set(ID, { droneId: "d1", oldId: "old" });

    await store.remove(ID);

    expect(store.waiting.has(ID)).toBe(false);
  });
});

describe("missions store live missions for a page", () => {
  const live = (id: string, droneId: string, state: "ACTIVE" | "DISPATCHING") =>
    missionFaketory.build({ id, drone_id: droneId, state });

  it("loads the live missions of every drone, whatever the panel's filter is", async () => {
    server.use(
      http.get(url("/missions"), ({ request }) => {
        const state = new URL(request.url).searchParams.get("state");
        const items = state === "ACTIVE" ? [live("a1", "d1", "ACTIVE")] : state === "DISPATCHING" ? [live("a2", "d2", "DISPATCHING")] : [];
        return HttpResponse.json({ items, next_cursor: null });
      }),
    );
    const store = useMissionsStore();
    store.filter.state = "COMPLETED";
    store.filter.droneId = "d9";

    await store.loadLive();

    expect(store.liveOf("d1")?.id).toBe("a1");
    expect(store.liveOf("d2")?.id).toBe("a2");
    expect(store.filter).toMatchObject({ state: "COMPLETED", droneId: "d9" });
  });

  it("keeps what it loaded when the panel loads its own, narrower list afterwards", async () => {
    server.use(
      http.get(url("/missions"), ({ request }) => {
        const state = new URL(request.url).searchParams.get("state");
        return HttpResponse.json({ items: state === "ACTIVE" ? [live("a1", "d1", "ACTIVE")] : [], next_cursor: null });
      }),
    );
    const store = useMissionsStore();
    await store.loadLive();

    store.setFilter({ state: "COMPLETED" });
    await vi.waitFor(() => expect(store.status.loaded).toBe(true));

    expect(store.liveOf("d1")?.id).toBe("a1");
  });

  it("leaves the panel's loaded flag alone", async () => {
    server.use(http.get(url("/missions"), () => HttpResponse.json({ items: [], next_cursor: null })));
    const store = useMissionsStore();

    await store.loadLive();

    expect(store.status.loaded).toBe(false);
  });
});

describe("missions store titles", () => {
  it("titles a mission without a name with its drone's name and stops, and with the drone's id until the drone is known", () => {
    const store = useMissionsStore();
    const mission = missionFaketory.build({ name: null, drone_id: "d1", waypoints: missionFaketory.waypoints(12) });
    expect(store.titleOf(mission)).toBe("d1 · 12 stops");

    useFleetStore().drones.set("d1", { id: "d1", name: "Sandbox drone 5", state: liveStateFaketory.build() });

    expect(store.titleOf(mission)).toBe("Sandbox drone 5 · 12 stops");
    expect(store.titleOf({ ...mission, name: "Harbour run" })).toBe("Harbour run");
  });
});
