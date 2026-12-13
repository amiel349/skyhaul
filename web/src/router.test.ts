import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory } from "vue-router";
import { fakeDb } from "../tests/fake-db";
import { authEndpoints } from "../tests/fake-endpoints";
import { userFaketory } from "../tests/faketories";
import { server } from "../tests/node-server";
import { createAppRouter } from "./router";
import { useAuthStore } from "./stores/auth";

vi.mock("./realtime/socket", async () => await import("../tests/fake-socket"));

beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
  server.use(...authEndpoints.happyPath); // the guard asks for a refresh first; no cookie answers 401
});

describe("router guard", () => {
  it("sends a visitor without a token to the login page, and a signed-in user away from it", async () => {
    const router = createAppRouter(createMemoryHistory());

    await router.push("/");
    expect(router.currentRoute.value.name).toBe("login");

    useAuthStore().token = "tok-1";
    await router.push("/some-page");
    await router.push("/login");
    expect(router.currentRoute.value.name).toBe("fleet");
  });

  it("keeps the missions page behind sign-in", async () => {
    const router = createAppRouter(createMemoryHistory());

    await router.push("/missions");

    expect(router.currentRoute.value.name).toBe("login");
    expect(router.currentRoute.value.query.next).toBe("/missions");
  });

  it("keeps a drone link as ?next= for the login page", async () => {
    const router = createAppRouter(createMemoryHistory());

    await router.push("/drones/d1");

    expect(router.currentRoute.value.name).toBe("login");
    expect(router.currentRoute.value.query.next).toBe("/drones/d1");
  });
});

describe("router entry of the public demo", () => {
  const open = () => createAppRouter(createMemoryHistory());

  it("starts a visitor session with the body {} when there is none and sandboxes are on", async () => {
    fakeDb.sandbox.enable();
    const router = open();

    await router.push("/");

    expect(router.currentRoute.value.name).toBe("fleet");
    expect(useAuthStore().user?.role).toBe("visitor");
    expect(fakeDb.sandbox.visitorRequests).toEqual([{ body: "{}", contentType: "application/json" }]);
  });

  it("restores a session on a reload without making a visitor", async () => {
    fakeDb.sandbox.enable();
    fakeDb.sessions.start(userFaketory.build({ role: "dispatcher" }));

    await open().push("/");

    expect(useAuthStore().user?.role).toBe("dispatcher");
    expect(fakeDb.sandbox.visitorRequests).toEqual([]);
  });

  it("makes no visitor on /login, nor on the way on from it", async () => {
    fakeDb.sandbox.enable();
    const router = open();

    await router.push("/login");
    await router.push("/drones/d1");

    expect(router.currentRoute.value.name).toBe("login");
    expect(fakeDb.sandbox.visitorRequests).toEqual([]);
  });

  it("makes no new visitor after signing out", async () => {
    fakeDb.sandbox.enable();
    const router = open();
    await router.push("/");

    await useAuthStore().signOut();
    await router.push("/login");
    await router.push("/");

    expect(router.currentRoute.value.name).toBe("login");
    expect(fakeDb.sandbox.visitorRequests).toHaveLength(1);
  });

  it("shows the daily-limit page on 429 visitor_daily_limit", async () => {
    server.use(authEndpoints.visitorRefused(429, "visitor_daily_limit"));
    const router = open();

    await router.push("/");

    expect(router.currentRoute.value.name).toBe("demo-limit");
  });

  it("does not replace a session it could not check (the refresh was rate limited) with a visitor", async () => {
    fakeDb.sandbox.enable();
    server.use(authEndpoints.refreshRespondWith(429));

    const router = open();
    await router.push("/");

    expect(router.currentRoute.value.name).toBe("login");
    expect(fakeDb.sandbox.visitorRequests).toEqual([]);
  });

  it("lets a signed-in visitor open /login, where staff sign in", async () => {
    fakeDb.sandbox.enable();
    const router = open();
    await router.push("/");

    await router.push("/login");

    expect(router.currentRoute.value.name).toBe("login");
  });

  it("keeps the alerts page behind sign-in, and opens it for a signed-in user", async () => {
    const router = createAppRouter(createMemoryHistory());

    await router.push("/alerts");
    expect(router.currentRoute.value.name).toBe("login");
    expect(router.currentRoute.value.query.next).toBe("/alerts");

    useAuthStore().token = "tok-1";
    await router.push("/alerts");
    expect(router.currentRoute.value.name).toBe("alerts");
  });

  it("keeps the logs page behind sign-in, with ?next= for the login page", async () => {
    const router = createAppRouter(createMemoryHistory());

    await router.push("/logs");

    expect(router.currentRoute.value.name).toBe("login");
    expect(router.currentRoute.value.query.next).toBe("/logs");
  });

  it("opens the logs page for an admin", async () => {
    const router = createAppRouter(createMemoryHistory());
    const auth = useAuthStore();
    auth.token = "tok-1";
    auth.user = userFaketory.build({ role: "admin" });

    await router.push("/logs");

    expect(router.currentRoute.value.name).toBe("logs");
  });

  it.each(["dispatcher", "viewer", "visitor"] as const)("sends a %s away from the logs page to the map", async (role) => {
    const router = createAppRouter(createMemoryHistory());
    const auth = useAuthStore();
    auth.token = "tok-1";
    auth.user = userFaketory.build({ role });

    await router.push("/logs");

    expect(router.currentRoute.value.name).toBe("fleet");
  });

  it("opens the feedback page for an admin", async () => {
    const router = createAppRouter(createMemoryHistory());
    const auth = useAuthStore();
    auth.token = "tok-1";
    auth.user = userFaketory.build({ role: "admin" });

    await router.push("/feedback");

    expect(router.currentRoute.value.name).toBe("feedback");
  });

  it.each(["dispatcher", "viewer", "visitor"] as const)("sends a %s away from the feedback page to the map", async (role) => {
    const router = createAppRouter(createMemoryHistory());
    const auth = useAuthStore();
    auth.token = "tok-1";
    auth.user = userFaketory.build({ role });

    await router.push("/feedback");

    expect(router.currentRoute.value.name).toBe("fleet");
  });

  it("sends a new visitor, made on the way in, to the map instead of the logs page", async () => {
    fakeDb.sandbox.enable();
    const router = createAppRouter(createMemoryHistory());

    await router.push("/logs");

    expect(router.currentRoute.value.name).toBe("fleet");
  });

  it("keeps the drones page behind sign-in, and opens it for a signed-in user", async () => {
    const router = createAppRouter(createMemoryHistory());

    await router.push("/drones");
    expect(router.currentRoute.value.name).toBe("login");
    expect(router.currentRoute.value.query.next).toBe("/drones");

    useAuthStore().token = "tok-1";
    await router.push("/drones");
    expect(router.currentRoute.value.name).toBe("drones");
  });

  it("keeps the map's drone page at /drones/:id apart from the drones table", async () => {
    const router = createAppRouter(createMemoryHistory());
    useAuthStore().token = "tok-1";

    await router.push("/drones/d1");

    expect(router.currentRoute.value.name).toBe("drone");
  });
});
