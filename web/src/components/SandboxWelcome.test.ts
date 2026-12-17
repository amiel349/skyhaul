import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import SandboxWelcome from "./SandboxWelcome.vue";

// Renders only the card; the sandbox store gets its state from the fake /sandbox, as on the page. The
// card is for a visitor whose last run is already over when the page opens (one with no run at all
// gets one started by itself).
async function renderWelcome() {
  fakeDb.sandbox.enable(sandboxFaketory.build({ state: "STOPPED" }));
  const view = await renderComponent(SandboxWelcome, { user: { role: "visitor" } });
  await useSandboxStore(view.pinia).init();
}

afterEach(() => page.viewport(1280, 800));

const heading = () => page.getByRole("heading", { name: "Fly a drone fleet" });

describe("SandboxWelcome", () => {
  it("welcomes a visitor back, starts nothing by itself, and starts five patrolling drones on Start simulation", async () => {
    await renderWelcome();
    await expect.element(heading()).toBeInTheDocument();
    await expect.element(page.getByText("A private simulation with five drones, just for you. Nothing to install, no sign-up."))
      .toBeInTheDocument();
    expect(fakeDb.sandbox.starts).toEqual([]);

    await userEvent.click(page.getByRole("button", { name: "Start simulation" }));

    await expect.poll(() => fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true }]);
  });

  it("keeps the card inside a 390 px page", async () => {
    await page.viewport(390, 800);
    await renderWelcome();
    await expect.element(heading()).toBeInTheDocument();

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderWelcome();
    await expect.element(heading()).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });
});
