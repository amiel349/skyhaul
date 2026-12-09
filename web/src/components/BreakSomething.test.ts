import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import type { User } from "../api/types";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { sandboxEndpoints } from "../../tests/fake-endpoints";
import { sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import BreakSomething from "./BreakSomething.vue";

const NS = sandboxFaketory.namespace(0);
const OWN = `${NS}-d001`;

// The section for one drone; the sandbox store gets its run from the fake /sandbox.
async function renderFor(droneId: string, role: User["role"] = "visitor", current = sandboxFaketory.build()) {
  fakeDb.sandbox.enable(current);
  const view = await renderComponent(BreakSomething, { props: { droneId }, user: { role } });
  await useSandboxStore(view.pinia).refresh();
}

const section = () => page.getByRole("region", { name: "Break something" });
const button = (name: string) => page.getByRole("button", { name });
const disclosure = () => button("Break something (demo)");
const dialog = () => page.getByRole("dialog", { name: "Drain the battery?" });
/** The three faults are folded away until the demo tools are opened. */
async function openTools() {
  await userEvent.click(disclosure());
}

describe("BreakSomething", () => {
  it.each([
    ["Drop link for 30 s", "LINK_LOSS_30S", "Link dropped for 30 s"],
    ["Reject next command", "NACK_NEXT", "will refuse its next command"],
    ["Drain battery", "BATTERY_DRAIN", "drains 20 times faster for 60 s"],
  ])("%s sends %s for this drone and says what happens", async (name, action, said) => {
    await renderFor(OWN);
    await openTools();

    await userEvent.click(button(name));
    if (action === "BATTERY_DRAIN") await userEvent.click(dialog().getByRole("button", { name: "Drain battery" }));

    await expect.element(page.getByRole("status")).toMatchTextContent(said);
    expect(fakeDb.sandbox.faults).toEqual([{ drone_id: OWN, action }]);
  });

  it("is folded into a Break something (demo) disclosure, with no permanent warning", async () => {
    await renderFor(OWN, "admin");

    await expect.element(disclosure()).toHaveAttribute("aria-expanded", "false");
    expect(button("Reject next command").elements()).toHaveLength(0); // folded away: not in the page's tree
    await expect.element(page.getByText(/may not recover/)).not.toBeInTheDocument();
    await openTools();
    await expect.element(button("Reject next command")).toBeVisible();
  });

  it("warns, in the confirm of Drain battery, that the drone may not recover, and drains nothing on Cancel", async () => {
    await renderFor(OWN, "admin");
    await openTools();

    await userEvent.click(button("Drain battery"));

    await expect.element(dialog()).toMatchTextContent("After a battery drain the drone may not recover. New simulation gives you fresh drones.");
    await userEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    await expect.element(dialog()).not.toBeInTheDocument();
    expect(fakeDb.sandbox.faults).toEqual([]);
  });

  it.each([
    [429, "rate_limited", 42, "Too many faults. Try again in 42 s."],
    [404, "not_found", undefined, "This drone is not in a running simulation any more."],
    [503, "simulator_unavailable", undefined, "The simulator did not take it. Try again."],
  ])("says why on %i and lets the user try again", async (status, code, retryAfter, message) => {
    await renderFor(OWN);
    await openTools();
    worker.use(sandboxEndpoints.faultRefused(status, code, { retryAfter }));

    await userEvent.click(button("Reject next command"));

    await expect.element(page.getByRole("alert")).toHaveTextContent(message);
    await expect.element(button("Reject next command")).toBeEnabled();
  });

  it.each([
    ["a drone outside the user's simulation", "d1", "admin", "RUNNING"],
    ["a simulation that is not running", OWN, "visitor", "STOPPING"],
    ["a role without sandbox:use", OWN, "dispatcher", "RUNNING"],
  ] as const)("is not there for %s", async (_, droneId, role, state) => {
    await renderFor(droneId, role, sandboxFaketory.build({ state }));

    await expect.element(section()).not.toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderFor(OWN);
    await openTools();
    await expect.element(button("Drain battery")).toBeVisible();

    expect(await axeViolations()).toEqual([]);
  });
});
