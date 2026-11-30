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

const WAYPOINTS = missionFaketory.waypoints(1);
const ID = missionFaketory.build().id;

const refusal = (status: number, error: string) =>
  HttpResponse.json<ApiError>({ error, detail: "Server detail", request_id: ID }, { status });

describe("missions store", () => {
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
