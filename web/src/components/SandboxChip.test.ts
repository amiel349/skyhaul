import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import type { User } from "../api/types";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { sandboxEndpoints } from "../../tests/fake-endpoints";
import { sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import SandboxChip from "./SandboxChip.vue";

// Renders only the chip (with its two dialogs), after the sandbox store asked what is running.
async function renderChip(role: User["role"] = "visitor", enabled = true) {
  if (enabled) fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 3 }));
  const view = await renderComponent(SandboxChip, { user: { role } });
  await useSandboxStore(view.pinia).init();
  return { sandbox: useSandboxStore(view.pinia) };
}

const chip = () => page.getByRole("group", { name: "Your simulation" });
const newButton = () => page.getByRole("button", { name: "New simulation" });
const stopButton = () => page.getByRole("button", { name: "Stop", exact: true });
const stopDialog = () => page.getByRole("dialog", { name: "Stop the simulation?" });

describe("SandboxChip", () => {
  it.each(["visitor", "admin"] as const)("shows a %s the state, the drone count and the controls", async (role) => {
    await renderChip(role);

    await expect.element(chip().getByRole("status")).toMatchTextContent("Running");
    await expect.element(chip().getByText("3 drones")).toBeInTheDocument();
    await expect.element(newButton()).toBeEnabled();
    await expect.element(stopButton()).toBeEnabled();
  });

  it.each(["dispatcher", "viewer"] as const)("is not there for a %s", async (role) => {
    await renderChip(role);

    await expect.element(chip()).not.toBeInTheDocument();
  });

  it("is not there for an admin while sandboxes are off", async () => {
    await renderChip("admin", false);

    await expect.element(chip()).not.toBeInTheDocument();
  });

  it("stops only after a confirmation, then waits with New simulation disabled", async () => {
    await renderChip();
    await userEvent.click(stopButton());
    await userEvent.click(stopDialog().getByRole("button", { name: "Cancel" }));
    expect(fakeDb.sandbox.stops).toBe(0);

    await userEvent.click(stopButton());
    await userEvent.click(stopDialog().getByRole("button", { name: "Stop simulation" }));

    await expect.element(chip().getByRole("status")).toMatchTextContent("Stopping");
    await expect.element(stopDialog()).not.toBeInTheDocument();
    await expect.element(newButton()).toBeDisabled();
    await expect.element(newButton()).toHaveAttribute("title", "Wait until the simulation has finished starting or stopping");
    await expect.element(stopButton()).not.toBeInTheDocument();
    expect(fakeDb.sandbox.stops).toBe(1);
  });

  it("says Not allowed when the server refuses the stop, and keeps the run", async () => {
    await renderChip();
    worker.use(sandboxEndpoints.respondWith("delete", 403));

    await userEvent.click(stopButton());
    await userEvent.click(stopDialog().getByRole("button", { name: "Stop simulation" }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    await expect.element(chip().getByRole("status")).toMatchTextContent("Running");
  });

  it("opens the New simulation dialog from the keyboard and gets the focus back", async () => {
    await renderChip();
    (newButton().element() as HTMLElement).focus();

    await userEvent.keyboard("{Enter}");
    await expect.element(page.getByRole("dialog", { name: "New simulation" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");

    await expect.element(page.getByRole("dialog", { name: "New simulation" })).not.toBeInTheDocument();
    await expect.element(newButton()).toHaveFocus();
  });
});
