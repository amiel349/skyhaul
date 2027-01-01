import { createPinia, disposePinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import type { Command } from "../api/types";
import { commandFaketory, liveStateFaketory, missionFaketory, sandboxFaketory, userFaketory } from "../../tests/faketories";
import { useAuthStore } from "./auth";
import { useFlightOutcomesStore } from "./flightOutcomes";
import { useSandboxStore } from "./sandbox";

const target = { lat: 32.01, lon: 34.81 };
const flying = liveStateFaketory.build({ target });
const hovering = liveStateFaketory.build({ flight_state: "HOVERING", ts: "2026-01-01T00:01:00Z" });
const accepted = commandFaketory.build({ type: "GOTO", status: "ACKED", payload: target as unknown as Command["payload"] });
const endedAt = "2026-01-01T00:02:00Z";
let pinia: ReturnType<typeof createPinia>;

function signIn(role: "dispatcher" | "visitor" = "dispatcher") {
  pinia = createPinia();
  setActivePinia(pinia);
  useAuthStore().user = userFaketory.build({ role });
  return useFlightOutcomesStore();
}

beforeEach(() => sessionStorage.clear());
afterEach(() => disposePinia(pinia));

describe("flight outcomes", () => {
  it("counts a linked hover after the matching accepted Go to exactly once", () => {
    const store = signIn();

    store.arrived("d1", flying, { ...hovering, link: "LOST" }, [accepted]);
    store.arrived("d1", flying, hovering, [{ ...accepted, type: "RETURN_HOME" }]);
    store.arrived("d1", flying, hovering, [{ ...accepted, payload: {} }]);
    expect(store.recent).toHaveLength(0);

    store.arrived("d1", flying, hovering, [accepted]);
    store.arrived("d1", flying, hovering, [accepted]);

    expect(store.unread).toBe(1);
    expect(store.forDrone("d1")?.kind).toBe("ARRIVED");
  });

  it("keeps mission history newest first while a later command clears only the row", () => {
    const store = signIn();
    store.missionEnded(missionFaketory.build({ state: "FAILED", ended_at: endedAt }), []);
    store.arrived("d1", flying, hovering, [accepted]);
    expect(store.recent.map(({ kind }) => kind)).toEqual(["FAILED", "ARRIVED"]);
    expect(store.forDrone("d1")?.kind).toBe("FAILED");

    store.commandSent(commandFaketory.build({ sent_at: "2026-01-01T00:03:00Z" }));

    expect(store.forDrone("d1")).toBeUndefined();
    expect(store.recent).toHaveLength(2);
  });

  it("restores read events and the row in the same browser session without replaying a toast", () => {
    const store = signIn();
    store.arrived("d1", flying, hovering, [accepted]);
    store.markRead();
    disposePinia(pinia);

    const reloaded = signIn();
    reloaded.arrived("d1", flying, hovering, [accepted]);

    expect(reloaded.recent).toHaveLength(1);
    expect(reloaded.unread).toBe(0);
    expect(reloaded.forDrone("d1")?.kind).toBe("ARRIVED");
    expect(reloaded.toast).toBeUndefined();
  });

  it("clears history and toasts when the browser switches accounts", () => {
    const store = signIn();
    store.arrived("d1", flying, hovering, [accepted]);

    useAuthStore().user = userFaketory.build({ id: "00000000-0000-4000-8000-000000000042" });

    expect(store.recent).toHaveLength(0);
    expect(store.forDrone("d1")).toBeUndefined();
    expect(store.toast).toBeUndefined();
  });

  it("shows command failures, in their order, before the routine news that waits", () => {
    vi.useFakeTimers();
    onTestFinished(() => void vi.useRealTimers());
    const store = signIn();
    const complete = (id: string) => store.missionEnded(missionFaketory.build({ id, state: "COMPLETED", ended_at: endedAt }), []);
    const fail = (id: string) => store.notice({ id, kind: "NO_ANSWER", droneId: "d1", at: endedAt, text: "Arm got no answer from d1" });
    complete("on-screen");
    complete("waiting");

    fail("first");
    fail("second");

    const shown = Array.from({ length: 5 }, () => {
      const id = store.toast?.id;
      vi.advanceTimersByTime(6000);
      return id;
    });
    expect(shown).toEqual(["mission:on-screen", "first", "second", "mission:waiting", undefined]);
  });

  it("only stores a visitor’s own sandbox events and drops them when the run ends", () => {
    const store = signIn("visitor");
    const own = sandboxFaketory.build();
    const ownId = own.drone_ids[0]!;
    const foreign = sandboxFaketory.build({ namespace: sandboxFaketory.namespace(1) });
    useSandboxStore().sandbox = own;
    const mission = missionFaketory.build({ drone_id: ownId, state: "ABORTED", ended_at: endedAt });

    store.missionEnded({ ...mission, id: "foreign", drone_id: foreign.drone_ids[0]! }, []);
    store.missionEnded(mission, []);
    expect(store.recent.map(({ droneId }) => droneId)).toEqual([ownId]);

    store.purgeNamespace(own.namespace);

    expect(store.recent).toHaveLength(0);
    expect(store.toast).toBeUndefined();
  });
});
