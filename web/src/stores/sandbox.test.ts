import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { http, HttpResponse } from "msw";
import { apiUrl } from "../../tests/api";
import { fakeDb } from "../../tests/fake-db";
import { alertEndpoints, commandEndpoints, droneEndpoints, sandboxEndpoints } from "../../tests/fake-endpoints";
import {
  alertFaketory,
  commandFaketory,
  droneStateEventFaketory,
  liveStateFaketory,
  sandboxFaketory,
  userFaketory,
} from "../../tests/faketories";
import { fake } from "../../tests/fake-socket";
import { server } from "../../tests/node-server";
import type { User } from "../api/types";
import { useAlertsStore } from "./alerts";
import { useAuthStore } from "./auth";
import { useCommandsStore } from "./commands";
import { useFleetStore } from "./fleet";
import { useSandboxStore } from "./sandbox";
import { provideHumanCheck, resetHumanCheck } from "../auth/humanCheck";
import { useSelectionStore } from "./selection";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  sessionStorage.clear();
  fake.reset();
  server.use(
    ...sandboxEndpoints.happyPath,
    ...droneEndpoints.happyPath,
    ...alertEndpoints.happyPath,
    ...commandEndpoints.happyPath,
  );
});

afterEach(() => {
  resetHumanCheck();
  useSandboxStore().reset();
  useFleetStore().stopRealtime();
  vi.useRealTimers();
});

/** The page's start: a signed-in user, the live socket (not connected yet) and the sandbox store. */
function openPage(role: User["role"] = "visitor") {
  const auth = useAuthStore();
  auth.token = "tok-1";
  auth.user = userFaketory.build({ role });
  const fleet = useFleetStore();
  fleet.startRealtime();
  return { auth, fleet, sandbox: useSandboxStore() };
}

const [OLD, NEW] = [sandboxFaketory.namespace(0), sandboxFaketory.namespace(1)];

describe("sandbox store", () => {
  it("follows the server's idle expiry forward, and an older push cannot move it back", async () => {
    const [early, late] = ["2026-01-01T12:10:00.000Z", "2026-01-01T12:15:00.000Z"];
    fakeDb.sandbox.enable(sandboxFaketory.build({ idle_expires_at: early }));
    const { sandbox } = openPage();
    await sandbox.init();

    sandbox.applyEvent(fakeDb.sandbox.move({ idle_expires_at: late }));
    sandbox.applyEvent(fakeDb.sandbox.move({ idle_expires_at: early }));

    expect(sandbox.sandbox?.idle_expires_at).toBe(late);
  });

  it("starts 5 patrolling drones by itself for a visitor who never had a run, until RUNNING", async () => {
    fakeDb.sandbox.enable();
    const { sandbox } = openPage();

    await sandbox.init();

    expect(sandbox.available).toBe(true);
    expect(fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true }]);
    expect(sandbox.screen).toBe("starting");
    // The socket was refused before there was a run: it is opened again for it.
    expect(fake.reconnects).toBe(1);

    fake.handlers?.onSandboxUpdated(fakeDb.sandbox.move({ state: "RUNNING" }));

    expect(sandbox.screen).toBeNull();
  });

  it.each(["RUNNING", "STARTING", "STOPPED", "FAILED"] as const)(
    "does not start a second run after a reload that finds one %s",
    async (state) => {
      fakeDb.sandbox.enable(sandboxFaketory.build({ state }));
      const { sandbox } = openPage();

      await sandbox.init();

      expect(sandbox.sandbox?.state).toBe(state);
      expect(fakeDb.sandbox.starts).toEqual([]);
    },
  );

  it.each([
    [true, true],
    [false, false],
  ])("never starts a run for an admin, and knows whether sandboxes are on (%s)", async (enabled, available) => {
    fakeDb.sandbox.enabled = enabled;
    const { sandbox } = openPage("admin");

    await sandbox.init();

    expect(sandbox.available).toBe(available);
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it.each([
    [503, "sandbox_capacity", "busy"],
    [429, "sandbox_daily_limit", "daily_limit"],
    [429, "rate_limited", "error"],
  ] as const)("answers %i %s with the %s screen", async (status, code, screen) => {
    fakeDb.sandbox.enable();
    server.use(sandboxEndpoints.startRefused(status, code));
    const { sandbox } = openPage();

    await sandbox.init();

    expect(fakeDb.sandbox.starts).toHaveLength(1);
    expect(sandbox.screen).toBe(screen);
  });

  it("asks the human check for a fresh token before each start when the server wants one", async () => {
    fakeDb.sandbox.enable();
    fakeDb.sandbox.siteKey = "site-key";
    let issued = 0;
    provideHumanCheck(async () => `token-${++issued}`);
    const { sandbox } = openPage();
    await sandbox.init();
    fake.handlers?.onSandboxUpdated(fakeDb.sandbox.move({ state: "RUNNING" }));

    await sandbox.start(); // New simulation

    expect(sandbox.challengeSiteKey).toBe("site-key");
    expect(fakeDb.sandbox.starts).toEqual([
      { drone_count: 5, patrols: true, challenge_token: "token-1" },
      { drone_count: 5, patrols: true, challenge_token: "token-2" },
    ]);
  });

  it("asks again for the check before a start when the first read failed, and never starts without a token", async () => {
    fakeDb.sandbox.enable();
    fakeDb.sandbox.siteKey = "site-key";
    provideHumanCheck(async () => "token-1");
    server.use(http.get(apiUrl("/sandbox/challenge"), () => HttpResponse.json({}, { status: 500 }), { once: true }));
    const { sandbox } = openPage();

    await sandbox.init();

    expect(fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true, challenge_token: "token-1" }]);
  });

  it("starts nothing and offers Try again when the human check fails", async () => {
    fakeDb.sandbox.enable();
    fakeDb.sandbox.siteKey = "site-key";
    provideHumanCheck(() => Promise.reject(new Error("no")));
    const { sandbox } = openPage();

    await sandbox.init();

    expect(fakeDb.sandbox.starts).toEqual([]);
    expect(sandbox.screen).toBe("error");
    expect(sandbox.problem?.message).toBe("Could not confirm that you're a person. Try again.");
  });

  it.each([
    [403, "challenge_failed", "Could not confirm that you're a person. Try again."],
    [503, "challenge_unavailable", "The check that you're a person is unavailable. Try again in a minute."],
  ] as const)("explains a start the server refuses with %i %s", async (status, code, message) => {
    fakeDb.sandbox.enable();
    server.use(sandboxEndpoints.startRefused(status, code));
    const { sandbox } = openPage();

    await sandbox.init();

    expect(sandbox.problem?.message).toBe(message);
  });

  it("says Failed, not the welcome, when the started run fails before the POST answers", async () => {
    fakeDb.sandbox.enable();
    let answer: () => void = () => {};
    const gate = new Promise<void>((resolve) => (answer = resolve));
    server.use(
      http.post(apiUrl("/sandbox"), async () => {
        await gate;
        return HttpResponse.json(sandboxFaketory.build({ namespace: NEW, state: "STARTING" }), { status: 201 });
      }),
    );
    const { sandbox } = openPage();
    const opened = sandbox.init(); // starts by itself
    await vi.waitFor(() => expect(sandbox.starting).toBe(true));

    sandbox.applyEvent(sandboxFaketory.build({ namespace: NEW, state: "FAILED" }));
    answer();
    await opened;

    expect(sandbox.screen).toBe("failed");
  });

  it("welcomes a visitor whose last run is over, but says Stopped for a run that ran in this tab", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "STOPPED" }));
    const first = openPage();
    await first.sandbox.init();
    expect(first.sandbox.screen).toBe("welcome");

    fakeDb.sandbox.enable(sandboxFaketory.build({ namespace: NEW, state: "RUNNING" }));
    await first.sandbox.refresh();
    expect(first.sandbox.screen).toBeNull();
    first.sandbox.applyEvent(fakeDb.sandbox.move({ state: "STOPPED" }));
    expect(first.sandbox.screen).toBe("stopped");

    // A reload of the same tab: the same user, a new page.
    const user = first.auth.user;
    first.sandbox.reset();
    setActivePinia(createPinia());
    const again = openPage();
    again.auth.user = user;
    await again.sandbox.init();

    expect(again.sandbox.screen).toBe("stopped");
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("follows the run another tab is starting when the server answers 409 sandbox_active", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "STOPPED" }));
    const { sandbox } = openPage();
    await sandbox.init();
    fakeDb.sandbox.current = sandboxFaketory.build({ namespace: NEW, state: "STARTING" });
    server.use(sandboxEndpoints.startRefused(409, "sandbox_active"));

    const result = await sandbox.start();

    expect(result.ok).toBe(false);
    expect(sandbox.screen).toBe("starting");
    expect(sandbox.sandbox?.namespace).toBe(NEW);
  });

  it("polls while the socket is down until the run is there, and not while it runs", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "STARTING" }));
    const { sandbox } = openPage();
    await sandbox.init();
    fakeDb.sandbox.move({ state: "RUNNING" });

    await vi.advanceTimersByTimeAsync(2000);
    await vi.waitFor(() => expect(sandbox.sandbox?.state).toBe("RUNNING"));
    const reads = fakeDb.sandbox.reads;
    await vi.advanceTimersByTimeAsync(60_000);

    // A request is activity: polling a running sandbox would keep a forgotten tab alive.
    expect(fakeDb.sandbox.reads).toBe(reads);
  });

  it("keeps the session when the socket is refused with sandbox_required", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "STOPPED", error: "idle_expired" }));
    const { auth, sandbox } = openPage();

    fake.handlers?.onSandboxRequired();

    await vi.waitFor(() => expect(sandbox.sandbox?.state).toBe("STOPPED"));
    expect(auth.token).toBe("tok-1");
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("opens a visitor's socket again after the server closes it, but not a staff socket", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    openPage();

    fake.handlers?.onDisconnect("io server disconnect");
    await vi.advanceTimersByTimeAsync(1000);

    expect(fake.reconnects).toBe(1);
    useFleetStore().stopRealtime();
    openPage("dispatcher");
    fake.handlers?.onDisconnect("io server disconnect");
    await vi.advanceTimersByTimeAsync(1000);
    expect(fake.reconnects).toBe(1);
  });

  it("does not reconnect a second time when the socket is already back", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    openPage();

    fake.handlers?.onDisconnect("io server disconnect");
    fake.handlers?.onConnect();
    await vi.advanceTimersByTimeAsync(1000);

    expect(fake.reconnects).toBe(0);
  });

  it("forgets the old run's drones, trails, alerts and commands, and nothing else, when the namespace changes", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ namespace: OLD }));
    const { fleet, sandbox } = openPage("admin");
    await sandbox.init();
    await vi.waitFor(() => expect(fleet.loaded.done).toBe(true));
    const alerts = useAlertsStore();
    const commands = useCommandsStore();
    const selection = useSelectionStore();
    const moved = (id: string) =>
      droneStateEventFaketory.build({
        drone_id: id,
        state: liveStateFaketory.build({
          position: { lat: 32.05, lon: 34.8, altitude_m: 1, heading_deg: 0, ground_speed_mps: 0 },
        }),
      });
    for (const id of [`${OLD}-d001`, "fleet-d001"]) {
      fleet.drones.set(id, { id, name: id, state: null });
      fleet.applyState(moved(id));
      alerts.applyUpdate(alertFaketory.build({ id: `alert-${id}`, drone_id: id }));
      commands.applyUpdate(commandFaketory.build({ id: `command-${id}`, drone_id: id }));
    }
    selection.select(`${OLD}-d001`);

    sandbox.applyEvent(sandboxFaketory.build({ namespace: NEW, state: "STARTING" }));

    const kept = ["fleet-d001"];
    expect([...fleet.drones.keys()]).toEqual(kept);
    expect([...fleet.trails.keys()]).toEqual(kept);
    expect([...alerts.byId.values()].map((a) => a.drone_id)).toEqual(kept);
    expect([...commands.byDrone.keys()]).toEqual(kept);
    expect(selection.selectedId).toBeNull();
    expect(selection.notice).toBeNull();

    // Nothing that still arrives for the old run brings it back, its sandbox events included.
    fleet.applyState(moved(`${OLD}-d001`));
    alerts.applyUpdate(alertFaketory.build({ id: "late", drone_id: `${OLD}-d001` }));
    commands.applyUpdate(commandFaketory.build({ id: "late", drone_id: `${OLD}-d001` }));
    sandbox.applyEvent(sandboxFaketory.build({ namespace: OLD, state: "STOPPED" }));
    expect([...fleet.drones.keys()]).toEqual(kept);
    expect(alerts.byId.size).toBe(1);
    expect([...commands.byDrone.keys()]).toEqual(kept);
    expect(sandbox.sandbox?.namespace).toBe(NEW);
  });

  it("never takes a run back to an earlier state", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "RUNNING" }));
    const { sandbox } = openPage();
    await sandbox.init();

    sandbox.applyEvent(sandboxFaketory.build({ state: "STARTING" }));

    expect(sandbox.sandbox?.state).toBe("RUNNING");
  });

  it("says a run is changing while it starts or stops, and not while it runs or is over", () => {
    const store = useSandboxStore();
    const changing = (state: "STARTING" | "RUNNING" | "STOPPING" | "STOPPED") => {
      store.sandbox = sandboxFaketory.build({ state });
      return store.changing;
    };

    expect([changing("STARTING"), changing("RUNNING"), changing("STOPPING"), changing("STOPPED")])
      .toEqual(["starting", null, "stopping", null]);
  });
});
