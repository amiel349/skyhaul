import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { User } from "../api/types";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { sandboxEndpoints } from "../../tests/fake-endpoints";
import { sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import SimulationMenu from "./SimulationMenu.vue";

// Renders only the menu (with its two dialogs), after the sandbox store asked what is running.
async function renderMenu(role: User["role"] = "visitor", enabled = true) {
  if (enabled) fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 5 }));
  const view = await renderComponent(SimulationMenu, { user: { role } });
  await useSandboxStore(view.pinia).init();
  return { sandbox: useSandboxStore(view.pinia) };
}

const menuButton = () => page.getByRole("button", { name: /^Simulation/ });
const menu = () => page.getByRole("group", { name: "Simulation", exact: true });
const newButton = () => page.getByRole("button", { name: "New simulation" });
const stopButton = () => page.getByRole("button", { name: "Stop", exact: true });
const stopDialog = () => page.getByRole("dialog", { name: "Stop the simulation?" });

afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow

describe("SimulationMenu", () => {
  it.each(["visitor", "admin"] as const)("shows a %s one button with the state and the drone count", async (role) => {
    await renderMenu(role);

    await expect.element(menuButton()).toHaveAccessibleName("Simulation · Running · 5");
    await expect.element(menuButton()).toHaveAttribute("aria-expanded", "false");
    await expect.element(page.getByText("Running", { exact: true }).first()).toBeVisible();
    await expect.element(menu()).not.toBeInTheDocument();
  });

  it.each(["dispatcher", "viewer"] as const)("is not there for a %s", async (role) => {
    await renderMenu(role);

    await expect.element(menuButton()).not.toBeInTheDocument();
  });

  it("explains the disabled simulation button to an admin while sandboxes are off", async () => {
    await renderMenu("admin", false);

    await expect.element(menuButton()).toHaveAttribute("aria-disabled", "true");
    await expect.element(menuButton()).toHaveAccessibleDescription("Simulations are unavailable on this server");
  });

  it("shows checking until the server confirms simulations are available", async () => {
    let markEntered = (): void => {};
    let release = (): void => {};
    const entered = new Promise<void>((resolve) => { markEntered = resolve; });
    const response = new Promise<void>((resolve) => { release = resolve; });
    worker.use(sandboxEndpoints.holdAvailability(markEntered, response));
    const view = await renderComponent(SimulationMenu, { user: { role: "admin" } });

    const loading = useSandboxStore(view.pinia).init();
    await entered;
    await expect.element(menuButton()).toHaveAccessibleDescription("Checking simulation availability");
    await expect.element(page.getByText("Checking…", { exact: true }).first()).toBeVisible();
    release();
    await loading;

    await expect.element(menuButton()).toHaveAccessibleName("Simulation · None");
    await expect.element(menuButton()).toBeEnabled();
  });

  it("lets an admin retry when the availability check fails", async () => {
    worker.use(sandboxEndpoints.availabilityFails());
    const view = await renderComponent(SimulationMenu, { user: { role: "admin" } });
    await useSandboxStore(view.pinia).init();
    const retry = page.getByRole("button", { name: "Retry checking simulation availability" });
    await expect.element(retry).toBeEnabled();
    worker.resetHandlers();
    fakeDb.sandbox.enable();

    await userEvent.click(retry);

    await expect.element(menuButton()).toHaveAccessibleName("Simulation · None");
    await expect.element(menuButton()).toBeEnabled();
  });

  it("opens a menu with the drones, the idle expiry, New simulation and Stop", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-01-01T12:00:00Z"), toFake: ["Date", "setInterval", "clearInterval"] });
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 5, idle_expires_at: "2026-01-01T12:10:00Z" }));
    const view = await renderComponent(SimulationMenu, { user: { role: "visitor" } });
    await useSandboxStore(view.pinia).init();

    await userEvent.click(menuButton());

    await expect.element(menuButton()).toHaveAttribute("aria-expanded", "true");
    await expect.element(menu().getByText("5 drones")).toBeVisible();
    await expect.element(menu().getByText("Stops for inactivity in 10 min")).toBeVisible();
    await expect.element(newButton()).toBeEnabled();
    await expect.element(stopButton()).toBeEnabled();
  });

  it("stops only after a confirmation, then shows Stopping with a spinner and closes the menu", async () => {
    await renderMenu();
    await userEvent.click(menuButton());
    await userEvent.click(stopButton());
    await userEvent.click(stopDialog().getByRole("button", { name: "Cancel" }));
    expect(fakeDb.sandbox.stops).toBe(0);

    await userEvent.click(stopButton());
    await userEvent.click(stopDialog().getByRole("button", { name: "Stop simulation" }));

    await expect.element(menuButton()).toHaveAccessibleName("Simulation · Stopping");
    await expect.element(page.getByTestId("sandbox-spinner")).toBeInTheDocument();
    await expect.element(stopDialog()).not.toBeInTheDocument();
    await expect.element(menu()).not.toBeInTheDocument();
    await expect.element(menuButton()).toHaveFocus();
    expect(fakeDb.sandbox.stops).toBe(1);
  });

  it("explains why New simulation waits while the run is stopping", async () => {
    await renderMenu();
    await userEvent.click(menuButton());
    await userEvent.click(stopButton());
    await userEvent.click(stopDialog().getByRole("button", { name: "Stop simulation" }));
    await userEvent.click(menuButton());

    await expect.element(newButton()).toHaveAttribute("aria-disabled", "true");
    await expect.element(newButton()).toHaveAccessibleDescription("Wait until the simulation has finished starting or stopping");
  });

  it("says Not allowed when the server refuses the stop, and keeps the run", async () => {
    await renderMenu();
    worker.use(sandboxEndpoints.respondWith("delete", 403));
    await userEvent.click(menuButton());

    await userEvent.click(stopButton());
    await userEvent.click(stopDialog().getByRole("button", { name: "Stop simulation" }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    await expect.element(menuButton()).toHaveAccessibleName("Simulation · Running · 5");
  });

  it("closes with Escape and gives the focus back to the button", async () => {
    await renderMenu();
    await userEvent.click(menuButton());
    await expect.element(menu()).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");

    await expect.element(menu()).not.toBeInTheDocument();
    await expect.element(menuButton()).toHaveFocus();
  });

  it("closes on a click outside", async () => {
    await renderMenu();
    const outside = document.createElement("button");
    outside.textContent = "Outside";
    document.body.append(outside);
    await userEvent.click(menuButton());

    await userEvent.click(page.getByRole("button", { name: "Outside" }));
    outside.remove();

    await expect.element(menu()).not.toBeInTheDocument();
  });

  it("opens the New simulation dialog from the keyboard, and Escape closes the dialog and the menu", async () => {
    await renderMenu();
    await userEvent.click(menuButton());
    (newButton().element() as HTMLElement).focus();

    await userEvent.keyboard("{Enter}");
    await expect.element(page.getByRole("dialog", { name: "New simulation" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");

    await expect.element(page.getByRole("dialog", { name: "New simulation" })).not.toBeInTheDocument();
    await expect.element(menu()).not.toBeInTheDocument();
    await expect.element(menuButton()).toHaveFocus();
  });

  it("keeps the state and the count in the button name when it is narrow, and drops the words", async () => {
    await page.viewport(600, 800);
    await renderMenu();

    await expect.element(menuButton()).toHaveAccessibleName("Simulation · Running · 5");
    await expect.element(page.getByTestId("sandbox-drone-count")).toBeVisible();
    // The visible text is a dot, the count and the chevron: far narrower than "Simulation · Running · 5".
    expect(menuButton().element().getBoundingClientRect().width).toBeLessThan(90);
  });

  it("has no accessibility violations, open or closed, in both themes", async () => {
    await renderMenu();

    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
      await userEvent.click(menuButton());
      expect(await axeViolations()).toEqual([]);
      await userEvent.keyboard("{Escape}");
    }
  });
});
