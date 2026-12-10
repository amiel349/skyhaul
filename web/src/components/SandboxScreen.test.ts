import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { sandboxEndpoints } from "../../tests/fake-endpoints";
import { sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import SandboxScreen from "./SandboxScreen.vue";

// Renders only the screen; the sandbox store gets its state from the fake /sandbox, as on the page.
async function renderScreen(current: ReturnType<typeof sandboxFaketory.build> | null) {
  fakeDb.sandbox.enable(current);
  const view = await renderComponent(SandboxScreen, { user: { role: "visitor" } });
  const sandbox = useSandboxStore(view.pinia);
  await sandbox.init();
  return { sandbox };
}

afterEach(() => page.viewport(1280, 800));

const heading = (name: string) => page.getByRole("heading", { name });

describe("SandboxScreen", () => {
  it("shows the starting screen while the drones are on the way, and nothing once they fly", async () => {
    const { sandbox } = await renderScreen(null);
    await expect.element(page.getByRole("status")).toMatchTextContent("Starting your simulation");

    sandbox.applyEvent(fakeDb.sandbox.move({ state: "RUNNING" }));

    await expect.element(heading("Starting your simulation")).not.toBeInTheDocument();
  });

  it.each([
    ["STOPPED", "idle_expired", "Simulation stopped", "It ended after a while without activity."],
    ["FAILED", "heartbeat_timeout", "Simulation failed", "A drone did not report in time."],
  ] as const)("says why a %s run ended and starts again", async (state, error, title, why) => {
    await renderScreen(sandboxFaketory.build({ state, error }));
    await expect.element(heading(title)).toBeInTheDocument();
    await expect.element(page.getByText(why)).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "Start again" }));

    await expect.element(heading("Starting your simulation")).toBeInTheDocument();
    await expect.poll(() => fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true }]);
  });

  it("shows the busy page on 503 sandbox_capacity, and Try again asks again", async () => {
    worker.use(sandboxEndpoints.startRefused(503, "sandbox_capacity"));
    await renderScreen(null);
    await expect.element(heading("The demo is busy")).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "Try again" }));

    await expect.poll(() => fakeDb.sandbox.starts).toHaveLength(2);
    await expect.element(heading("The demo is busy")).toBeInTheDocument();
  });

  it("shows the daily-limit page on 429 sandbox_daily_limit, with nothing to retry", async () => {
    worker.use(sandboxEndpoints.startRefused(429, "sandbox_daily_limit"));

    await renderScreen(null);

    await expect.element(heading("Daily simulation limit reached")).toBeInTheDocument();
    await expect.element(page.getByRole("button")).not.toBeInTheDocument();
  });

  it("reads the run again, and starts none, when it could not be read", async () => {
    worker.use(sandboxEndpoints.respondWith("get", 500));
    await renderScreen(sandboxFaketory.build({ state: "STOPPED" }));
    await expect.element(page.getByText("Could not reach your simulation")).toBeInTheDocument();
    worker.resetHandlers(...sandboxEndpoints.happyPath);

    await userEvent.click(page.getByRole("button", { name: "Try again" }));

    await expect.element(heading("Simulation stopped")).toBeInTheDocument();
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("shows progress while starting and an icon once the run has stopped", async () => {
    const { sandbox } = await renderScreen(null);
    expect(page.getByTestId("sandbox-screen-starting").element().querySelector(".spin")).toBeTruthy();

    sandbox.applyEvent(fakeDb.sandbox.move({ state: "STOPPED", error: "idle_expired" }));

    await expect.element(page.getByTestId("sandbox-screen-stopped")).toBeVisible();
    expect(page.getByTestId("sandbox-screen-stopped").element().querySelector("[data-icon='info']")).toBeTruthy();
  });

  it.each([390, 1100])("keeps the card inside the page at %i px", async (width) => {
    await page.viewport(width, 800);
    await renderScreen(sandboxFaketory.build({ state: "STOPPED", error: "idle_expired" }));

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderScreen(sandboxFaketory.build({ state: "FAILED", error: "simulator_error" }));

    expect(await axeViolations()).toEqual([]);
  });
});
