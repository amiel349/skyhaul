import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import { computed, ref } from "vue";
import { alertFaketory, commandFaketory, droneFaketory, liveStateFaketory, userFaketory } from "../../tests/faketories";
import { fakeDb } from "../../tests/fake-db";
import { commandEndpoints } from "../../tests/fake-endpoints";
import { server } from "../../tests/node-server";
import { useAlertsStore } from "../stores/alerts";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useAuthStore } from "../stores/auth";
import { useAlertGoHome } from "./useAlertGoHome";

// AlertList and AlertsView exercise the controls. Here we exercise the shared state across both surfaces.
describe("useAlertGoHome", () => {
  beforeEach(() => setActivePinia(createPinia()));

  const home = (role: "dispatcher" | "viewer", now = ref(Date.now())) => {
    useAuthStore().user = userFaketory.build({ role });
    return useAlertGoHome(computed(() => []), now);
  };

  it.each(["LOW_BATTERY", "CRITICAL_BATTERY"] as const)("offers Go home on an open %s alert to a dispatcher", (code) => {
    expect(home("dispatcher").offers(alertFaketory.build({ code }))).toBe(true);
  });

  it("does not offer it on other alerts, cleared ones, or to a viewer", () => {
    const dispatcher = home("dispatcher");
    expect(dispatcher.offers(alertFaketory.build({ code: "LINK_LOST" }))).toBe(false);
    expect(dispatcher.offers(alertFaketory.build({ cleared_at: "2026-01-01T00:06:00Z" }))).toBe(false);
    expect(home("viewer").offers(alertFaketory.build())).toBe(false);
  });

  it("blocks a redundant return only while the report, aircraft link and socket are fresh", () => {
    const now = ref(Date.now());
    const action = home("dispatcher", now);
    const alert = alertFaketory.build();
    const state = liveStateFaketory.build({ flight_state: "RETURNING", last_seen_at: new Date(now.value).toISOString() });
    const fleet = useFleetStore();
    const connection = useConnectionStore();
    fleet.drones.set("d1", droneFaketory.build({ state }));
    connection.set("live");

    expect(action.blocked(alert)).toBe("Already returning home");
    connection.set("reconnecting");
    expect(action.blocked(alert)).toBeNull();
    connection.set("live");
    fleet.applyState({ drone_id: "d1", state: { ...state, link: "LOST" } });
    expect(action.blocked(alert)).toBeNull();
    fleet.applyState({ drone_id: "d1", state });
    expect(action.blocked(alert)).toBe("Already returning home");
    now.value += 6_000;
    expect(action.blocked(alert)).toBeNull();
  });

  it("shares one pending return across surfaces, keeps its receipt on its own row and releases a missed reply", async () => {
    server.use(commandEndpoints.respondWith(202));
    const now = ref(Date.now());
    const tray = home("dispatcher", now);
    const low = alertFaketory.build();
    const critical = alertFaketory.build({ id: "critical", code: "CRITICAL_BATTERY" });

    const sending = tray.send(low);
    const page = home("dispatcher", now);
    expect(page.going(critical)).toBe(true);
    expect(page.going(alertFaketory.build({ drone_id: "d2" }))).toBe(false);
    await page.send(critical);
    await sending;

    expect(fakeDb.commands.requests).toHaveLength(1);
    expect(page.outcome(critical)).toBeNull();
    expect(page.outcome(low)?.text).toContain("Waiting for the drone");
    expect(page.going(critical)).toBe(true);
    now.value += 11_000;
    expect(page.going(critical)).toBe(false);
    expect(page.outcome(low)?.text).toContain("Check the drone before retrying");
    useCommandsStore().applyUpdate(commandFaketory.build({ id: "cmd-1", type: "RETURN_HOME", status: "ACKED", late: true }));
    expect(page.outcome(low)?.text).toContain("accepted Return home");
    useAlertsStore().purgeNamespace("d1");
    expect(tray.outcome(low)).toBeNull();
  });

  it("bounds a stalled POST across views and ignores its late error after a retry", async () => {
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    server.use(commandEndpoints.respondWith(503, { gate }));
    const now = ref(Date.now());
    const tray = home("dispatcher", now);
    const page = home("dispatcher", now);
    const alert = alertFaketory.build();
    const stalled = tray.send(alert);
    await expect.poll(() => fakeDb.commands.requests.length).toBe(1);
    expect(page.going(alert)).toBe(true);
    now.value += 31_000;
    expect(page.going(alert)).toBe(false);
    expect(page.outcome(alert)?.text).toContain("Request unconfirmed");
    server.use(commandEndpoints.respondWith(429, { retryAfter: 45 }));
    await page.send(alert);
    release();
    await stalled;

    expect(fakeDb.commands.requests).toHaveLength(2);
    expect(tray.outcome(alert)?.text).toContain("wait 45 s");
    now.value += 46_000;
    expect(tray.outcome(alert)).toBeNull();
  });

  it("waits thirty seconds for a queued command, then retires the warning", () => {
    const alert = alertFaketory.build();
    const now = ref(Date.now());
    const action = home("dispatcher", now);
    const receipt = { droneId: alert.drone_id, commandId: "queued", receivedAt: now.value };
    const store = useAlertsStore();
    store.homeRequests.set(alert.drone_id, receipt);
    store.homeReceipts.set(alert.id, receipt);
    useCommandsStore().applyUpdate(commandFaketory.build({ id: "queued", type: "RETURN_HOME", status: "PENDING" }));

    now.value += 11_000;
    expect(action.going(alert)).toBe(true);
    now.value += 19_000;
    expect(action.going(alert)).toBe(false);
    expect(action.outcome(alert)?.text).toContain("Check the drone");
    now.value += 30_000;
    expect(action.outcome(alert)).toBeNull();
  });

  it("drops a reply from the previous session", async () => {
    server.use(commandEndpoints.respondWith(202));
    const action = home("dispatcher");
    const alert = alertFaketory.build();

    const sending = action.send(alert);
    useAlertsStore().reset();
    await sending;

    expect(action.going(alert)).toBe(false);
    expect(action.outcome(alert)).toBeNull();
  });
});
