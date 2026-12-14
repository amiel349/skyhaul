import { createPinia, setActivePinia } from "pinia";
import { commandFaketory } from "../../tests/faketories";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Body } from "../../tests/api";
import { fake } from "../../tests/fake-socket";
import { fakeDb } from "../../tests/fake-db";
import { commandEndpoints } from "../../tests/fake-endpoints";
import { loginOk, server, url } from "../../tests/node-server";
import { useAuthStore } from "./auth";
import { useCommandsStore } from "./commands";
import { useFleetStore } from "./fleet";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  fake.reset();
});

const status = (id: string, over: Parameters<typeof commandFaketory.build>[0] = {}) => commandFaketory.build({ id, ...over });

describe("commands store", () => {
  it("merges command.updated by id: a late reply wins over TIMED_OUT, an older status never wins", () => {
    const store = useCommandsStore();
    store.applyUpdate(status("c1", { status: "SENT" }));
    store.applyUpdate(status("c1", { status: "TIMED_OUT" }));
    store.applyUpdate(status("c1", { status: "SENT" })); // older, ignored
    expect(store.forDrone("d1").map((c) => c.status)).toEqual(["TIMED_OUT"]);

    store.applyUpdate(status("c1", { status: "ACKED", late: true }));

    expect(store.forDrone("d1")).toHaveLength(1);
    expect(store.forDrone("d1")[0]).toMatchObject({ status: "ACKED", late: true });
  });

  it.each(["ACKED", "NACKED"] as const)("keeps a %s reply when an older FAILED snapshot arrives", (reply) => {
    const store = useCommandsStore();
    store.applyUpdate(status("c1", { status: reply }));

    store.applyUpdate(status("c1", { status: "FAILED" }));

    expect(store.forDrone("d1")[0]?.status).toBe(reply);
  });

  it("adds no row for a duplicate event", () => {
    const store = useCommandsStore();
    store.applyUpdate(status("c1", { status: "ACKED" }));
    store.applyUpdate(status("c1", { status: "ACKED" }));

    expect(store.forDrone("d1")).toHaveLength(1);
  });

  it("merges an event that arrives before the 202 answer and keeps the newer status", async () => {
    server.use(
      http.post(url("/drones/d1/commands"), () => {
        // The reply event is processed while the request is still being answered.
        useCommandsStore().applyUpdate(status("c1", { status: "ACKED" }));
        return HttpResponse.json(status("c1", { status: "SENT" }), { status: 202 });
      }),
    );
    const store = useCommandsStore();

    const result = await store.send("d1", "ARM", {});

    expect(result.ok).toBe(true);
    expect(store.forDrone("d1")).toHaveLength(1);
    expect(store.forDrone("d1")[0]?.status).toBe("ACKED");
  });

  it("refreshes the recorded command rows after a partial fly-to without resending", async () => {
    server.use(commandEndpoints.flyToRespondWith(503, { confirmed: 1 }), ...commandEndpoints.happyPath);
    const store = useCommandsStore();
    await store.load("d1");
    expect(store.forDrone("d1")).toEqual([]);

    await store.flyTo("d1", { lat: 32.07, lon: 34.81, altitude_m: 30 });

    await expect.poll(() => store.forDrone("d1").map(({ type, status }) => [type, status])).toEqual([
      ["GOTO", "FAILED"],
      ["TAKEOFF", "FAILED"],
      ["ARM", "SENT"],
    ]);
    expect(fakeDb.commands.flyToRequests).toHaveLength(1);
  });

  it("looks past the first page even if an older accepted movement is cached", async () => {
    server.use(
      http.get(url("/drones/d1/commands"), ({ request }) =>
        HttpResponse.json(new URL(request.url).searchParams.get("cursor")
          ? { items: [status("go", { type: "GOTO", status: "ACKED" })], next_cursor: null }
          : { items: [status("speed", { type: "SET_SPEED", status: "ACKED" })], next_cursor: "older" }),
      ),
    );
    const commands = useCommandsStore();

    commands.applyUpdate(status("old", { type: "GOTO", status: "ACKED", created_at: "2025-01-01T00:00:00Z" }));

    await commands.loadMovement("d1", () => true);

    expect(commands.forDrone("d1").map((row) => row.id)).toContain("go");
  });

  it("shares a map refresh with the log that opens alongside it", async () => {
    let requests = 0;
    server.use(
      http.get(url("/drones/d1/commands"), () => {
        requests++;
        return HttpResponse.json({ items: [], next_cursor: null });
      }),
    );
    const commands = useCommandsStore();

    await Promise.all([commands.loadMovement("d1", () => true), commands.load("d1")]);

    expect(requests).toBe(1);
  });

  it("starts a new map read while an earlier history response is still pending", async () => {
    let release = (): void => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    let calls = 0;
    server.use(http.get(url("/drones/d1/commands"), async () => {
      if (++calls === 1) {
        await held;
        return HttpResponse.json({ items: [], next_cursor: null });
      }
      return HttpResponse.json({ items: [status("new", { type: "GOTO", status: "ACKED" })], next_cursor: null });
    }));
    const commands = useCommandsStore();
    const prior = commands.loadMovement("d1", () => false);
    try {
      await expect.poll(() => calls).toBe(1);

      await commands.loadMovement("d1", () => true);

      expect(calls).toBe(2);
      expect(commands.forDrone("d1").map((row) => row.id)).toEqual(["new"]);
    } finally {
      release();
      await prior;
    }
  });

  it("stops paging when the request no longer belongs to the selected target", async () => {
    let calls = 0;
    server.use(http.get(url("/drones/d1/commands"), () => {
      calls++;
      return HttpResponse.json({ items: [], next_cursor: calls === 1 ? "older" : null });
    }));

    await useCommandsStore().loadMovement("d1", () => false);

    expect(calls).toBe(1);
  });

  it("loads the history newest first", async () => {
    server.use(
      http.get(url("/drones/d1/commands"), () =>
        HttpResponse.json({
          items: [
            status("a", { created_at: "2026-01-01T00:00:00Z" }),
            status("b", { created_at: "2026-01-01T00:05:00Z" }),
          ],
          next_cursor: null,
        }),
      ),
    );
    const store = useCommandsStore();

    await store.load("d1");

    expect(store.forDrone("d1").map((c) => c.id)).toEqual(["b", "a"]);
  });

  it("sends {type, payload} per command type", async () => {
    const bodies: Body<"/drones/{drone_id}/commands", "post">[] = [];
    server.use(
      http.post(url("/drones/d1/commands"), async ({ request }) => {
        bodies.push((await request.json()) as Body<"/drones/{drone_id}/commands", "post">);
        return HttpResponse.json(status(`c${bodies.length}`), { status: 202 });
      }),
    );
    const store = useCommandsStore();

    await store.send("d1", "ARM", {});
    await store.send("d1", "TAKEOFF", { altitude_m: 30 });
    await store.send("d1", "GOTO", { lat: 32, lon: 34, altitude_m: 40 });
    await store.send("d1", "SET_SPEED", { speed_mps: 8 });

    expect(bodies).toEqual([
      { type: "ARM", payload: {} },
      { type: "TAKEOFF", payload: { altitude_m: 30 } },
      { type: "GOTO", payload: { lat: 32, lon: 34, altitude_m: 40 } },
      { type: "SET_SPEED", payload: { speed_mps: 8 } },
    ]);
  });

  it("reuses the Idempotency-Key when the same attempt is retried, and a new one after success", async () => {
    const keys: string[] = [];
    let fail = true;
    server.use(
      http.post(url("/drones/d1/commands"), ({ request }) => {
        keys.push(request.headers.get("Idempotency-Key") ?? "");
        if (fail) return HttpResponse.json({ error: "command_not_sent", detail: "x" }, { status: 503 });
        return HttpResponse.json(status("c1"), { status: 202 });
      }),
    );
    const store = useCommandsStore();

    const first = await store.send("d1", "TAKEOFF", { altitude_m: 30 });
    fail = false;
    await store.send("d1", "TAKEOFF", { altitude_m: 30 });
    await store.send("d1", "TAKEOFF", { altitude_m: 30 });

    expect(first).toMatchObject({ ok: false, kind: "not_sent" });
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
  });

  it("is emptied on logout, and a command.updated event reaches it through the fleet store", async () => {
    server.use(loginOk);
    const auth = useAuthStore();
    await auth.login("a@skyhaul.dev", "pw");
    useFleetStore().startRealtime();
    fake.handlers?.onCommandUpdated(status("c1", { status: "ACKED" }));
    const store = useCommandsStore();
    expect(store.forDrone("d1")).toHaveLength(1);

    auth.logout();

    expect(store.forDrone("d1")).toHaveLength(0);
  });
});
