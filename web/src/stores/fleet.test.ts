import { createPinia, setActivePinia } from "pinia";
import { droneFaketory, droneStateEventFaketory, liveStateFaketory } from "../../tests/faketories";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fake } from "../../tests/fake-socket";
import { listDrones, loginOk, server, url } from "../../tests/node-server";
import type { DroneLiveState } from "../api/types";
import { useAuthStore } from "./auth";
import { useConnectionStore } from "./connection";
import { useFleetStore } from "./fleet";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  fake.reset();
});

async function signedIn() {
  server.use(loginOk);
  const auth = useAuthStore();
  await auth.login("a@skyhaul.dev", "pw");
  return auth;
}

describe("fleet store", () => {
  it("loads drones, moves a marker on drone.state, adds unknown ones, drops stale events", async () => {
    await signedIn();
    server.use(
      listDrones([droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2", state: null })]),
      http.get(url("/drones/d9"), () => HttpResponse.json(droneFaketory.build({ id: "d9" }))),
    );
    const fleet = useFleetStore();
    await fleet.loadAll();
    expect(fleet.drones.get("d1")?.state?.position?.lat).toBe(32.0);

    const moved = liveStateFaketory.build({ ts: "2026-01-01T00:00:20.000Z" });
    moved.position = { ...moved.position!, lat: 32.5 };
    fleet.applyState(droneStateEventFaketory.build({ drone_id: "d1", state: moved }));
    expect(fleet.drones.get("d1")?.state?.position?.lat).toBe(32.5);

    fleet.applyState(
      droneStateEventFaketory.build({ drone_id: "d1", state: liveStateFaketory.build({ ts: "2026-01-01T00:00:05.000Z" }) }),
    );
    expect(fleet.drones.get("d1")?.state?.position?.lat).toBe(32.5);

    fleet.applyState(droneStateEventFaketory.build({ drone_id: "d9" }));
    expect(fleet.drones.has("d9")).toBe(true);
  });

  it("refetches and replaces its state after a reconnect, showing Reconnecting meanwhile", async () => {
    await signedIn();
    server.use(listDrones([droneFaketory.build({ id: "d1" })]));
    const fleet = useFleetStore();
    const connection = useConnectionStore();
    fleet.startRealtime();
    fake.handlers!.onConnect();
    expect(connection.status).toBe("live");

    fake.handlers!.onDisconnect("transport close");
    expect(connection.status).toBe("reconnecting");

    server.use(listDrones([droneFaketory.build({ id: "d2" })]));
    fake.handlers!.onConnect();
    await vi.waitFor(() => expect([...fleet.drones.keys()]).toEqual(["d2"]));
    expect(connection.status).toBe("live");
  });

  it("keeps the list order when a state arrives, and puts a new drone in id order", () => {
    const fleet = useFleetStore();
    fleet.drones.set("d2", { id: "d2", name: "b", state: null });
    fleet.drones.set("d1", { id: "d1", name: "a", state: null });
    expect(fleet.list.map((d) => d.id)).toEqual(["d1", "d2"]);

    fleet.applyState(droneStateEventFaketory.build({ drone_id: "d2" }));
    expect(fleet.list.map((d) => d.id)).toEqual(["d1", "d2"]);
  });

  it("loads one drone by id, and reports a 404 as not_found", async () => {
    await signedIn();
    server.use(
      http.get(url("/drones/d9"), () => HttpResponse.json(droneFaketory.build({ id: "d9", name: "Nine" }))),
      http.get(url("/drones/nope"), () => new HttpResponse(null, { status: 404 })),
    );
    const fleet = useFleetStore();

    expect(await fleet.loadOne("d9")).toBe("ok");
    expect(fleet.drones.get("d9")?.name).toBe("Nine");
    expect(await fleet.loadOne("nope")).toBe("not_found");
  });

  it("logs out with Session expired when the socket answers token_expired", async () => {
    const auth = await signedIn();
    useFleetStore().startRealtime();

    fake.handlers!.onAuthError("token_expired");

    expect(auth.token).toBeNull();
    expect(auth.notice).toBe("expired");
    expect(fake.open).toBe(false);
  });
});

describe("fleet store delete", () => {
  const removal = (status: number, headers: Record<string, string> = {}) =>
    http.delete(url("/drones/d1"), () => new HttpResponse(null, { status, headers }));

  async function holdingD1() {
    await signedIn();
    const fleet = useFleetStore();
    fleet.drones.set("d1", { id: "d1", name: "One", state: null });
    return fleet;
  }

  it("takes the drone out of the list once the server deleted it", async () => {
    const fleet = await holdingD1();
    server.use(removal(204));

    const result = await fleet.remove("d1");

    expect(result).toEqual({ ok: true });
    expect(fleet.drones.has("d1")).toBe(false);
    expect(fleet.removing.has("d1")).toBe(false);
  });

  it("treats a 404 as already gone and takes the drone out of the list", async () => {
    const fleet = await holdingD1();
    server.use(removal(404));

    const result = await fleet.remove("d1");

    expect(result).toEqual({ ok: true });
    expect(fleet.drones.has("d1")).toBe(false);
  });

  it("keeps the drone and records why when the server refuses", async () => {
    const fleet = await holdingD1();
    server.use(removal(403));

    const result = await fleet.remove("d1");

    expect(result).toEqual({ ok: false, message: "Not allowed" });
    expect(fleet.drones.has("d1")).toBe(true);
    expect(fleet.removeError.get("d1")).toBe("Not allowed");
  });

  it("reports a 429 as rate limited with the wait the server named", async () => {
    const fleet = await holdingD1();
    server.use(removal(429, { "Retry-After": "7" }));

    const result = await fleet.remove("d1");

    expect(result).toEqual({ ok: false, message: "Too many requests, wait 7 s", rateLimited: true, retryAfterS: 7 });
  });

  it("keeps the drone and says the server could not be reached on a network error", async () => {
    const fleet = await holdingD1();
    server.use(http.delete(url("/drones/d1"), () => HttpResponse.error()));

    const result = await fleet.remove("d1");

    expect(result).toEqual({ ok: false, message: "Could not reach the server" });
    expect(fleet.drones.has("d1")).toBe(true);
  });

  it("shows the server's own words for a 409", async () => {
    const fleet = await holdingD1();
    server.use(
      http.delete(url("/drones/d1"), () =>
        HttpResponse.json({ error: "drone_busy", detail: "Drone has a live mission", request_id: "r1" }, { status: 409 }),
      ),
    );

    const result = await fleet.remove("d1");

    expect(result).toEqual({ ok: false, message: "Drone has a live mission" });
    expect(fleet.removeError.get("d1")).toBe("Drone has a live mission");
  });

  it("ignores a drone.state for a deleted drone, and a later load that still lists it", async () => {
    const fleet = await holdingD1();
    server.use(removal(204));
    await fleet.remove("d1");

    fleet.applyState(droneStateEventFaketory.build({ drone_id: "d1" }));
    server.use(listDrones([droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" })]));
    await fleet.loadAll();

    expect([...fleet.drones.keys()]).toEqual(["d2"]);
  });

  it("forgets the deleted ids on clear", async () => {
    const fleet = await holdingD1();
    server.use(removal(204));
    await fleet.remove("d1");

    fleet.clear();
    fleet.applyState(droneStateEventFaketory.build({ drone_id: "d1" }));

    expect(fleet.drones.has("d1")).toBe(true);
  });

  it("clears an earlier failure when the next try starts", async () => {
    const fleet = await holdingD1();
    server.use(removal(403));
    await fleet.remove("d1");
    server.use(removal(204));

    await fleet.remove("d1");

    expect(fleet.removeError.has("d1")).toBe(false);
  });
});

describe("fleet store trails", () => {
  let seconds = 0;
  /** A `drone.state` event, newer than the one before it, at `lat`. */
  const moved = (id: string, lat: number, over: Partial<DroneLiveState> = {}) =>
    droneStateEventFaketory.build({
      drone_id: id,
      state: liveStateFaketory.build({
        position: { lat, lon: 34.8, altitude_m: 20, heading_deg: 0, ground_speed_mps: 5 },
        ts: new Date(Date.UTC(2026, 0, 1, 1, 0, ++seconds)).toISOString(),
        ...over,
      }),
    });
  const lats = (fleet: ReturnType<typeof useFleetStore>, id: string) => fleet.trails.get(id)?.points.map((p) => p.lat);

  function knownDrone() {
    const fleet = useFleetStore();
    fleet.drones.set("d1", { id: "d1", name: "One", state: null });
    return fleet;
  }

  it("keeps the last 180 positions of a drone", () => {
    const fleet = knownDrone();

    for (let i = 0; i < 185; i++) fleet.applyState(moved("d1", 32 + i * 0.001));

    expect(lats(fleet, "d1")).toHaveLength(180);
    expect(lats(fleet, "d1")![0]).toBeCloseTo(32.005, 6);
    expect(lats(fleet, "d1")![179]).toBeCloseTo(32.184, 6);
  });

  it("skips a position less than about 5 m from the last stored one", () => {
    const fleet = knownDrone();

    fleet.applyState(moved("d1", 32));
    fleet.applyState(moved("d1", 32.00003)); // about 3 m
    fleet.applyState(moved("d1", 32.00006)); // about 7 m from the stored point

    expect(lats(fleet, "d1")).toEqual([32, 32.00006]);
  });

  it("keeps the trail of a LOST or LANDED drone", () => {
    const fleet = knownDrone();
    fleet.applyState(moved("d1", 32));
    fleet.applyState(moved("d1", 32.001));

    fleet.applyState(moved("d1", 32.001, { link: "LOST" }));
    fleet.applyState(moved("d1", 32.001, { flight_state: "LANDED", position: null }));

    expect(lats(fleet, "d1")).toEqual([32, 32.001]);
  });

  it("clears the trail of a removed drone, and every trail on logout", async () => {
    const auth = await signedIn();
    server.use(listDrones([droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" })]));
    const fleet = useFleetStore();
    await fleet.loadAll();
    fleet.applyState(moved("d1", 32.001));
    fleet.applyState(moved("d2", 32.002));

    server.use(listDrones([droneFaketory.build({ id: "d1" })]));
    await fleet.loadAll();
    expect([...fleet.trails.keys()]).toEqual(["d1"]);

    auth.logout();
    expect(fleet.trails.size).toBe(0);
  });
});
