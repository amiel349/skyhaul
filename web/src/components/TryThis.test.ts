import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { useAlertsStore } from "../stores/alerts";
import { useCommandsStore } from "../stores/commands";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { alertFaketory, commandFaketory, sandboxFaketory, userFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import TryThis from "./TryThis.vue";

const [NS, NEXT_NS] = [sandboxFaketory.namespace(0), sandboxFaketory.namespace(1)];
const DRONE = `${NS}-d001`;
const ME = userFaketory.build().id;

// The checklist of a running simulation; the test plays what the socket would feed the stores.
async function renderList(route = "/") {
  fakeDb.sandbox.enable(sandboxFaketory.build({ namespace: NS }));
  const view = await renderComponent(TryThis, { route, user: { role: "visitor" } });
  const sandbox = useSandboxStore(view.pinia);
  await sandbox.refresh();
  return { view, sandbox, commands: useCommandsStore(view.pinia), alerts: useAlertsStore(view.pinia) };
}

const pill = () => page.getByRole("button", { name: /^Try this/ });
const panel = () => page.getByRole("region", { name: "Try this" });
const step = (label: string) => page.getByRole("listitem").filter({ hasText: label });
const count = () => page.getByTestId("try-this-count"); // a number inside the pill, which has no role of its own
const openPanel = () => userEvent.click(pill());
const accepted = (id: string, type: "GOTO" | "RETURN_HOME", drone = DRONE) =>
  commandFaketory.build({ id, drone_id: drone, type, status: "ACKED" });
const lostLink = (over = {}) =>
  alertFaketory.build({ drone_id: DRONE, code: "LINK_LOST", source: "DERIVED", ...over });

describe("TryThis", () => {
  it("is a Try this 1/4 pill in the header: the steps stay hidden until it is opened", async () => {
    const { commands } = await renderList();
    commands.applyUpdate(accepted("c1", "RETURN_HOME"));

    await expect.element(pill()).toHaveAccessibleName("Try this 1/4");
    await expect.element(panel()).not.toBeInTheDocument();
    await openPanel();

    await expect.element(pill()).toHaveAttribute("aria-expanded", "true");
    await expect.element(panel().getByRole("listitem")).toHaveLength(4);
  });

  it("shows the pill on the Map page only, where its steps can be done", async () => {
    await renderList("/alerts");

    await expect.element(pill()).not.toBeInTheDocument();
  });

  it("closes the popover with Escape and puts the focus back on the pill", async () => {
    await renderList();
    await openPanel();

    await userEvent.keyboard("{Escape}");

    await expect.element(panel()).not.toBeInTheDocument();
    await expect.element(pill()).toHaveFocus();
  });

  it("ticks each step when the stores observe it, with a way to do the next one", async () => {
    const { commands, alerts } = await renderList();
    await expect.element(count()).toHaveTextContent("0/4");
    await openPanel();

    commands.applyUpdate(accepted("c1", "RETURN_HOME"));
    await expect.element(step("Send a drone home")).toMatchTextContent("(done)");
    await expect.element(page.getByText(/^Next: .*GOTO/)).toBeInTheDocument();
    commands.applyUpdate(accepted("c2", "GOTO"));
    alerts.applyUpdate(lostLink());
    await expect.element(step("Cut a drone's link")).toMatchTextContent("(done)");
    await expect.element(step("Acknowledge the LINK_LOST alert")).toMatchTextContent("(to do)");
    alerts.applyUpdate(lostLink({ acknowledged_by: ME, acknowledged_at: "2026-01-01T00:00:10Z" }));

    await expect.element(count()).toHaveTextContent("4/4");
    await expect.element(page.getByText(/^All done/)).toBeInTheDocument();
  });

  it("ignores a refused command, another fleet's drone and someone else's acknowledgement", async () => {
    const { commands, alerts } = await renderList();

    commands.applyUpdate(commandFaketory.build({ id: "c1", drone_id: DRONE, type: "GOTO", status: "NACKED" }));
    commands.applyUpdate(accepted("c2", "RETURN_HOME", "d1"));
    alerts.applyUpdate(lostLink({ acknowledged_by: "someone-else", acknowledged_at: "2026-01-01T00:00:10Z" }));

    await expect.element(count()).toHaveTextContent("1/4"); // only the lost link
    await openPanel();
    await expect.element(step("Cut a drone's link")).toMatchTextContent("(done)");
  });

  it("keeps the ticks over a reload and starts over for a new simulation", async () => {
    const first = await renderList();
    first.commands.applyUpdate(accepted("c1", "GOTO"));
    await expect.element(count()).toHaveTextContent("1/4");
    await first.view.unmount();

    const { sandbox } = await renderList(); // fresh stores: nothing to observe, only what was kept
    await expect.element(count()).toHaveTextContent("1/4");
    sandbox.applyEvent(sandboxFaketory.build({ namespace: NEXT_NS, state: "STARTING" }));
    sandbox.applyEvent(sandboxFaketory.build({ namespace: NEXT_NS }));

    await expect.element(count()).toHaveTextContent("0/4");
  });

  it("stays dismissed for this simulation", async () => {
    const first = await renderList();
    await openPanel();

    await userEvent.click(page.getByRole("button", { name: "Dismiss the checklist" }));
    await expect.element(pill()).not.toBeInTheDocument();
    await first.view.unmount();
    await renderList();

    await expect.element(pill()).not.toBeInTheDocument();
  });

  it("still ticks when sessionStorage is not available", async () => {
    for (const method of ["getItem", "setItem"] as const) {
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new DOMException("blocked", "SecurityError");
      });
    }
    const { commands } = await renderList();

    commands.applyUpdate(accepted("c1", "GOTO"));

    await expect.element(count()).toHaveTextContent("1/4");
  });

  it("has no accessibility violations, open or closed, in both themes", async () => {
    await renderList();

    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
      await openPanel();
      expect(await axeViolations()).toEqual([]);
      await userEvent.keyboard("{Escape}");
    }
  });
});
