// What store.remove() says about a rate limit, which a bulk run needs to stop at the first one.
import { createPinia, setActivePinia } from "pinia";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fake } from "../../tests/fake-socket";
import { missionFaketory } from "../../tests/faketories";
import { server, url } from "../../tests/node-server";
import { useMissionsStore } from "./missions";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  fake.reset();
});

const ID = missionFaketory.build().id;
const limited = (headers: Record<string, string>) =>
  http.delete(url("/missions/:id"), () =>
    HttpResponse.json({ error: "rate_limited", detail: "Error", request_id: ID }, { status: 429, headers }),
  );

describe("missions store remove result", () => {
  it("flags a 429 as rate limited with its Retry-After, and keeps the message", async () => {
    server.use(limited({ "Retry-After": "12" }));
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build());

    const result = await store.remove(ID);

    expect(result).toEqual({ ok: false, message: "Too many requests, wait 12 s", rateLimited: true, retryAfterS: 12 });
  });

  it("flags a 429 without Retry-After as rate limited with no wait", async () => {
    server.use(limited({}));
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build());

    const result = await store.remove(ID);

    expect(result).toEqual({ ok: false, message: "Too many requests, wait", rateLimited: true });
  });

  it("does not flag another failure as rate limited", async () => {
    server.use(
      http.delete(url("/missions/:id"), () =>
        HttpResponse.json({ error: "forbidden", detail: "Error", request_id: ID }, { status: 403 }),
      ),
    );
    const store = useMissionsStore();
    store.applyUpdate(missionFaketory.build());

    const result = await store.remove(ID);

    expect(result).toEqual({ ok: false, message: "Not allowed" });
  });
});
