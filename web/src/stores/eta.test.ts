import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { droneFaketory, droneStateEventFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { listDrones, loginOk, server } from "../../tests/node-server";
import type { DroneLiveState } from "../api/types";
import { useAuthStore } from "./auth";
import { useEtaStore } from "./eta";
import { useFleetStore } from "./fleet";

beforeEach(() => {
  setActivePinia(createPinia());
  vi.useRealTimers();
});

// 1000 m north of the faketory position, at the default 10 m/s: 100 s.
const FAR = { lat: 32.009, lon: 34.8 };

async function fleetWith(state: DroneLiveState) {
  server.use(loginOk, listDrones([droneFaketory.build({ id: "d1", state })]));
  await useAuthStore().login("a@skyhaul.dev", "pw");
  const fleet = useFleetStore();
  await fleet.loadAll();
  return fleet;
}

/** A newer telemetry message: the drone is `lat` north-south of its start. */
function moveTo(lat: number, ts: string) {
  const state = liveStateFaketory.build({ target: FAR, ts });
  state.position = { ...state.position!, lat };
  useFleetStore().applyState(droneStateEventFaketory.build({ drone_id: "d1", state }));
}

describe("eta store", () => {
  it("keeps the text for 15 s, then follows the drone", async () => {
    await fleetWith(liveStateFaketory.build({ target: FAR }));
    const eta = useEtaStore();
    expect(eta.forDrone("d1", 0)).toBe("about 2 min");

    moveTo(32.0085, "2026-01-01T00:00:20Z"); // 15 s of flight left
    const within = eta.forDrone("d1", 14_000);
    const after = eta.forDrone("d1", 15_000);

    expect(within).toBe("about 2 min");
    expect(after).toBe("arriving");
  });

  it("says delayed once the time since the first estimate passes it by 50%", async () => {
    await fleetWith(liveStateFaketory.build({ target: FAR }));
    const eta = useEtaStore();
    eta.forDrone("d1", 0); // first estimate: 100 s

    const onTime = eta.forDrone("d1", 150_000);
    const late = eta.forDrone("d1", 166_000);

    expect(onTime).not.toBe("delayed");
    expect(late).toBe("delayed");
  });

  it("starts a new first estimate for a new target", async () => {
    await fleetWith(liveStateFaketory.build({ target: FAR }));
    const eta = useEtaStore();
    eta.forDrone("d1", 0);
    const next = liveStateFaketory.build({ target: { lat: 32.018, lon: 34.8 }, ts: "2026-01-01T00:05:00Z" });
    useFleetStore().applyState(droneStateEventFaketory.build({ drone_id: "d1", state: next }));

    expect(eta.forDrone("d1", 200_000)).toBe("about 3 min");
  });

  it("has no text when the drone is unknown or has no target", async () => {
    await fleetWith(liveStateFaketory.build({ target: null }));
    const eta = useEtaStore();

    expect(eta.forDrone("d1")).toBeNull();
    expect(eta.forDrone("nobody")).toBeNull();
  });

  it("gives an active mission its next stop and end, and nothing once the last stop is reached", async () => {
    await fleetWith(liveStateFaketory.build());
    const eta = useEtaStore();
    const mission = missionFaketory.build({ state: "ACTIVE", waypoint_index: 0 });

    expect(eta.forMission(mission, 0)).toEqual({ nextStop: "about 2 min", end: "about 4 min" });
    expect(eta.forMission({ ...mission, waypoint_index: 2 }, 0)).toBeNull();
    expect(eta.forMission({ ...mission, state: "PLANNED" }, 0)).toBeNull();
  });
});
