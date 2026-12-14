import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, nextTick } from "vue";
import { createMemoryHistory } from "vue-router";
import { authEndpoints } from "../../tests/fake-endpoints";
import { missionFaketory, userFaketory } from "../../tests/faketories";
import { server } from "../../tests/node-server";
import { createAppRouter } from "../router";
import { useAuthStore } from "../stores/auth";
import { useFlightOutcomesStore } from "../stores/flightOutcomes";
import { useDocumentTitle } from "./useDocumentTitle";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  sessionStorage.clear();
  document.title = "Skyhaul";
  server.use(...authEndpoints.happyPath); // the guard asks for a refresh first; no cookie answers 401
});

// The composable reads the route, so it runs inside a tiny host on the app's own router.
function host() {
  const router = createAppRouter(createMemoryHistory());
  mount(defineComponent({ setup: () => { useDocumentTitle(); return () => null; } }), { global: { plugins: [router] } });
  return router;
}

function signIn() {
  const auth = useAuthStore();
  auth.user = userFaketory.build({ role: "admin" });
  auth.token = "tok-1";
}

describe("useDocumentTitle", () => {
  it("names the page first, on every page", async () => {
    const router = host();
    await router.push("/login");
    expect(document.title).toBe("Sign in · Skyhaul");

    signIn();
    const pages = { "/": "Map", "/drones/d1": "Map", "/drones": "Fleet", "/missions": "Missions", "/alerts": "Alerts", "/logs": "Logs", "/feedback": "Feedback" };
    for (const [path, name] of Object.entries(pages)) {
      await router.push(path);
      expect(document.title, path).toBe(`${name} · Skyhaul`);
    }
  });

  it("prefixes the unread count, and drops it once the bell is read or cleared", async () => {
    signIn();
    const router = host();
    await router.push("/missions");
    const outcomes = useFlightOutcomesStore();

    outcomes.missionEnded(missionFaketory.build({ id: "m1", state: "COMPLETED", ended_at: "2026-01-01T00:02:00Z" }), []);
    outcomes.missionEnded(missionFaketory.build({ id: "m2", state: "FAILED", ended_at: "2026-01-01T00:03:00Z" }), []);
    await nextTick();
    expect(document.title).toBe("(2) Missions · Skyhaul");

    outcomes.markRead();
    await nextTick();
    expect(document.title).toBe("Missions · Skyhaul");

    outcomes.missionEnded(missionFaketory.build({ id: "m3", state: "ABORTED", ended_at: "2026-01-01T00:04:00Z" }), []);
    await nextTick();
    expect(document.title).toBe("(1) Missions · Skyhaul");

    outcomes.clear();
    await nextTick();
    expect(document.title).toBe("Missions · Skyhaul");
  });
});
