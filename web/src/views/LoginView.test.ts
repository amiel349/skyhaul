import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { useAuthStore } from "../stores/auth";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { fakeDb } from "../../tests/fake-db";
import { authEndpoints } from "../../tests/fake-endpoints";
import { userFaketory } from "../../tests/faketories";
import LoginView from "./LoginView.vue";

// Renders LoginView on the app's router (nobody is signed in, so /login is reachable).
async function renderLogin(route = "/login") {
  const { pinia, router } = await renderComponent(LoginView, { route });
  return { pinia, router };
}

afterEach(() => page.viewport(1280, 800));

const submitButton = () => page.getByRole("button", { name: "Sign in" });

async function signIn(email: string, password: string) {
  await userEvent.fill(page.getByLabelText("Email"), email);
  await userEvent.fill(page.getByLabelText("Password"), password);
  await userEvent.click(submitButton());
}

describe("LoginView", () => {
  it("blocks empty fields", async () => {
    await renderLogin();

    await userEvent.click(submitButton());

    await expect.element(page.getByRole("alert")).toHaveTextContent("Enter email and password");
    await expect.element(page.getByLabelText("Email")).toHaveAccessibleDescription("Enter email and password");
  });

  it("shows wrong credentials as one message", async () => {
    fakeDb.users.add(userFaketory.build({ email: "a@skyhaul.dev" }), "pw");
    await renderLogin();

    await signIn("a@skyhaul.dev", "bad");

    await expect.element(page.getByRole("alert")).toHaveTextContent("Wrong email or password");
  });

  it("shows the Retry-After hint on a 429", async () => {
    worker.use(authEndpoints.respondWith(429, { retryAfter: 30 }));
    await renderLogin();

    await signIn("a@skyhaul.dev", "pw");

    await expect.element(page.getByRole("alert")).toHaveTextContent("Try again later (in 30 s)");
  });

  it("signs in, keeps the token in the store and goes to the page it came from", async () => {
    fakeDb.users.add(userFaketory.build({ email: "a@skyhaul.dev" }), "pw");
    const { pinia, router } = await renderLogin("/login?next=/drones/d1");

    await signIn("a@skyhaul.dev", "pw");

    await expect.poll(() => router.currentRoute.value.name).toBe("drone");
    expect(useAuthStore(pinia).token).toBe("tok-1");
  });

  it("says Session expired when the session ended", async () => {
    const { pinia } = await renderLogin();

    useAuthStore(pinia).logout("expired");

    await expect.element(page.getByRole("status")).toHaveTextContent("Session expired. Sign in again.");
  });

  it("offers no demo while sandboxes are off", async () => {
    await renderLogin();

    await expect.element(submitButton()).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Try the demo" })).not.toBeInTheDocument();
  });

  it("creates no visitor by itself, and Try the demo makes one and opens the fleet", async () => {
    fakeDb.sandbox.enable();
    const { pinia, router } = await renderLogin();
    await expect.element(page.getByRole("button", { name: "Try the demo" })).toBeInTheDocument();
    expect(fakeDb.sandbox.visitorRequests).toEqual([]);

    await userEvent.click(page.getByRole("button", { name: "Try the demo" }));

    await expect.poll(() => router.currentRoute.value.name).toBe("fleet");
    expect(useAuthStore(pinia).user?.role).toBe("visitor");
  });

  it("goes to the daily-limit page when the demo has no visits left", async () => {
    fakeDb.sandbox.enable();
    worker.use(authEndpoints.visitorRefused(429, "visitor_daily_limit"));
    const { router } = await renderLogin();

    await userEvent.click(page.getByRole("button", { name: "Try the demo" }));

    await expect.poll(() => router.currentRoute.value.name).toBe("demo-limit");
  });

  it("puts Sign in first and Try the demo after an or divider", async () => {
    fakeDb.sandbox.enable();
    await renderLogin();

    await expect.element(page.getByText("or", { exact: true })).toBeVisible();
    const signIn = submitButton().element().compareDocumentPosition(page.getByRole("button", { name: "Try the demo" }).element());
    expect(signIn & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each([390, 1100])("keeps the card inside the page at %i px", async (width) => {
    await page.viewport(width, 800);
    fakeDb.sandbox.enable();
    await renderLogin();
    await expect.element(page.getByRole("button", { name: "Try the demo" })).toBeVisible();

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.sandbox.enable();
    await renderLogin();
    await expect.element(page.getByRole("button", { name: "Try the demo" })).toBeVisible();

    expect(await axeViolations()).toEqual([]);
  });
});
