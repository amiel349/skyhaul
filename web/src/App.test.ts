import { page, userEvent } from "vitest/browser";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App.vue";
import { useAuthStore } from "./stores/auth";
import { fake } from "../tests/fake-socket";
import { renderComponent } from "../tests/render";
import { fakeDb } from "../tests/fake-db";
import { userFaketory } from "../tests/faketories";

// The live socket is the one thing the real fleet page reaches outside the page.
vi.mock("./realtime/socket", async () => await import("../tests/fake-socket"));

// Renders App on the app's router, so the pages are the real login and fleet pages.
async function renderApp(route: string, signedIn = false) {
  const { pinia, router } = await renderComponent(App, {
    route,
    user: signedIn ? { role: "dispatcher" } : undefined,
  });
  return { pinia, router };
}

beforeEach(() => fake.reset());

describe("App", () => {
  it("renders the page of the current route inside the app shell", async () => {
    await renderApp("/login");

    // The shell is a plain wrapper with no role or text, so it is found by its test id.
    await expect.element(page.getByTestId("app-shell")).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
  });

  it("leaves a protected page for the login page when the token is gone", async () => {
    const { pinia, router } = await renderApp("/", true);
    await expect.element(page.getByRole("list")).toBeInTheDocument();

    useAuthStore(pinia).token = null;

    await expect.poll(() => router.currentRoute.value.name).toBe("login");
    await expect.element(page.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
  });

  it("restores the session on a reload from the refresh cookie, without the login page", async () => {
    fakeDb.sessions.start(userFaketory.build());

    const { pinia, router } = await renderApp("/");

    await expect.element(page.getByRole("list")).toBeInTheDocument();
    expect(router.currentRoute.value.name).toBe("fleet");
    expect(useAuthStore(pinia).token).toBe("tok-2");
  });

  it("shows the login page on a reload when there is no valid cookie", async () => {
    const { router } = await renderApp("/");

    await expect.element(page.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(router.currentRoute.value.name).toBe("login");
  });

  it("opens the socket once per page and closes the one it leaves, on a Map, Alerts, Map round trip", async () => {
    await renderApp("/", true);
    await expect.poll(() => fake.opened).toBe(1);

    await userEvent.click(page.getByRole("link", { name: "Alerts" }));
    await expect.element(page.getByRole("heading", { name: "Alerts", level: 1 })).toBeInTheDocument();
    await userEvent.click(page.getByRole("link", { name: "Map" }));
    await expect.element(page.getByRole("list").first()).toBeInTheDocument();

    expect(fake.opened).toBe(3);
    expect(fake.closed).toBe(2);
    expect(fake.open).toBe(true);
  });
});
