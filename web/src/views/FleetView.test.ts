import { alertFaketory, droneFaketory, missionFaketory, sandboxFaketory, userFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { User } from "../api/types";
import { ROLE_PERMISSIONS } from "../auth/permissions";
import { useAuthStore } from "../stores/auth";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useSelectionStore } from "../stores/selection";
import { fake } from "../../tests/fake-socket";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { fakeDb } from "../../tests/fake-db";
import { droneEndpoints } from "../../tests/fake-endpoints";
import FleetView from "./FleetView.vue";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => fake.reset());

// Renders FleetView signed in as a dispatcher, with its real children (list, map, panel, splitters).
// It keeps the URL and the selection in step, so it runs on the app's router.
async function renderView(route = "/") {
  const view = await renderComponent(FleetView, { route, user: { role: "dispatcher" } });
  return { pinia: view.pinia, view, router: view.router };
}

async function renderViewAs(role: User["role"], route = "/") {
  return renderComponent(FleetView, { route, user: { role } });
}

const NS = sandboxFaketory.namespace(0);
const button = (name: string | RegExp) => page.getByRole("button", { name, exact: typeof name === "string" });

const ALL_ROLES = Object.keys(ROLE_PERMISSIONS) as User["role"][];
const OPERATORS: User["role"][] = ["admin", "dispatcher", "visitor"];
const SANDBOX_OWNERS: User["role"][] = ["admin", "visitor"];

/** Every control of the page that changes something, and who is shown it (issue 44). */
const CONTROLS = [
  { name: "Command form", find: () => page.getByRole("form", { name: "Send a command" }), roles: OPERATORS },
  { name: "Send", find: () => button("Send"), roles: OPERATORS },
  { name: "Pick on map", find: () => button("Pick on map"), roles: OPERATORS },
  { name: "Command log", find: () => page.getByRole("region", { name: "Command log" }), roles: OPERATORS },
  { name: "Acknowledge an alert", find: () => button(/^Acknowledge /), roles: OPERATORS },
  { name: "Remove an alert", find: () => button(/^Remove LOW_BATTERY /), roles: OPERATORS },
  { name: "Remove filtered alerts", find: () => button(/^Remove \d+ filtered/), roles: OPERATORS },
  { name: "Go home on a battery alert", find: () => button(/^Go home: /), roles: OPERATORS },
  { name: "Drop link", find: () => button("Drop link for 30 s"), roles: SANDBOX_OWNERS },
  { name: "Reject next command", find: () => button("Reject next command"), roles: SANDBOX_OWNERS },
  { name: "Drain battery", find: () => button("Drain battery"), roles: SANDBOX_OWNERS },
  { name: "New simulation", find: () => button("New simulation"), roles: SANDBOX_OWNERS },
  { name: "Ask SkyhaulAI", find: () => button("Ask SkyhaulAI"), roles: SANDBOX_OWNERS },
  { name: "Stop the simulation", find: () => button("Stop"), roles: SANDBOX_OWNERS },
  // There are no admin screens yet, for anyone.
  { name: "Admin menu", find: () => page.getByRole("link", { name: /admin|users|audit/i }), roles: [] },
];

/** The buttons that only change what this user sees (and what GOTO needs: Pick on map is above). */
const VIEW_ONLY_BUTTONS = [
  /^Account menu for /,
  /^Drone view$/,
  /^Missions$/,
  /^Open drone /,
  /^(?!Go home).*Drone one/,
  /^Zoom (in|out)$/,
  /^Dismiss the checklist$/,
];

const nameOf = (element: Element) => (element.getAttribute("aria-label") ?? element.textContent ?? "").trim();

const bar = (name: string) => page.getByRole("separator", { name });
const focus = (name: string) => (bar(name).element() as HTMLElement).focus();

describe("FleetView", () => {
  it("loads the drones and opens the live socket on mount, and closes it on leaving", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" }));
    const { pinia, view } = await renderView();

    await expect.poll(() => useFleetStore(pinia).list.length).toBe(2);
    expect(fake.open).toBe(true);

    await view.unmount();
    expect(fake.open).toBe(false);
  });

  it("puts the selected drone in the URL", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1" }));
    const { pinia, router } = await renderView();
    await expect.poll(() => useFleetStore(pinia).list.length).toBe(1);

    useSelectionStore(pinia).select("d1");

    await expect.poll(() => router.currentRoute.value.fullPath).toBe("/drones/d1");
  });

  it("selects the drone named in the URL, loading it by id when the list does not have it yet", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    const { pinia } = await renderView("/drones/d1");

    await expect.poll(() => useSelectionStore(pinia).selectedId).toBe("d1");
    expect(useFleetStore(pinia).drones.get("d1")?.name).toBe("Alpha");
  });

  it("flags an id in the URL that the API does not know", async () => {
    const { pinia, router } = await renderView("/drones/nope");

    await expect.poll(() => useSelectionStore(pinia).notFoundId).toBe("nope");
    expect(router.currentRoute.value.fullPath).toBe("/drones/nope");
  });

  it("shows the top-bar navigation with the map as the current page", async () => {
    await renderView();

    await expect.element(page.getByRole("link", { name: "Map" })).toHaveAttribute("aria-current", "page");
    await expect.element(page.getByRole("link", { name: "Alerts" })).toHaveAttribute("href", "/alerts");
  });

  it("says so when there are no drones, and shows the empty alerts placeholder", async () => {
    await renderView();

    await expect.element(page.getByText("No drones yet")).toBeInTheDocument();
    await expect.element(page.getByText("No alerts", { exact: true })).toBeInTheDocument();
  });

  it("shows the alert count in the Alerts section, not in the top bar", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: "00000000-0000-4000-8000-0000000000a1" }));
    await renderView();

    await expect
      .element(page.getByRole("region", { name: "Alerts" }).getByRole("status", { name: "1 alert, 1 unread" }))
      .toBeInTheDocument();
    await expect.element(page.getByRole("banner").getByRole("status", { name: /alerts?(, \d+ unread)?$/ })).not.toBeInTheDocument();
  });

  it("says so when the drones cannot be loaded", async () => {
    worker.use(droneEndpoints.respondWith(500));
    await renderView();

    await expect.element(page.getByRole("alert")).toHaveTextContent("Could not load the drones");
  });

  it("resizes a panel with the keyboard within its limits, and Home, End and Enter jump and reset", async () => {
    await renderView();
    focus("Resize fleet list");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "270");

    await userEvent.keyboard("{ArrowRight}");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "286");
    await userEvent.keyboard("{Shift>}{ArrowLeft}{/Shift}");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "222");
    await userEvent.keyboard("{Home}{ArrowLeft}");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "200");
    await userEvent.keyboard("{End}");
    const max = bar("Resize fleet list").element().getAttribute("aria-valuemax") ?? "";
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", max);
    await userEvent.keyboard("{Enter}");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "270");

    // The right panel grows when its divider moves left.
    focus("Resize drone panel");
    await userEvent.keyboard("{ArrowLeft}");
    await expect.element(bar("Resize drone panel")).toHaveAttribute("aria-valuenow", "346");
  });

  it("changes the map height with a pointer drag", async () => {
    await renderView();
    await expect.element(page.getByText("No drones yet")).toBeInTheDocument(); // the layout has settled
    const handle = bar("Resize map and alerts");
    await expect.element(handle).toHaveAttribute("aria-valuenow", "420");
    const rect = handle.element().getBoundingClientRect();
    // A dot 50px above the bar's centre, placed in page coordinates so it stays put if the page scrolls.
    const target = document.createElement("div");
    target.style.cssText = `position: absolute; width: 2px; height: 2px; left: ${rect.left + window.scrollX + rect.width / 2}px; top: ${rect.top + window.scrollY + rect.height / 2 - 51}px`; // the dot is 2px: its centre is 1px below its top
    document.body.append(target);

    await userEvent.dragAndDrop(handle, target);
    target.remove();

    await expect.element(handle).toHaveAttribute("aria-valuenow", "370");
  });

  it.each(ALL_ROLES)("shows a %s exactly the controls the role may use", async (role) => {
    // GOTO shows Pick on map: the drone is hovering, so the form can open on a command it can take.
    const id = `${NS}-d001`;
    fakeDb.drones.add(droneFaketory.build({ id, name: "Drone one" }));
    fakeDb.alerts.add(alertFaketory.build({ id: "00000000-0000-4000-8000-0000000000a1", drone_id: id }));
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 1 }));
    const { pinia } = await renderViewAs(role, `/drones/${id}`);
    await expect.element(page.getByRole("heading", { name: "Live map" })).toBeInTheDocument();
    await expect.element(page.getByText("LOW_BATTERY", { exact: true })).toBeInTheDocument();
    await expect.poll(() => useSelectionStore(pinia).selectedId).toBe(id);
    const picker = page.getByRole("combobox", { name: "Command" });
    if (OPERATORS.includes(role)) await userEvent.selectOptions(picker, "GOTO");

    for (const control of CONTROLS) {
      if (control.roles.includes(role)) await expect.element(control.find(), { message: control.name }).toBeInTheDocument();
      else await expect.element(control.find(), { message: control.name }).not.toBeInTheDocument();
    }
    // A new button has to be added to the table above (or, if it changes nothing, to the view-only list).
    const listed = CONTROLS.flatMap((control) => control.find().elements());
    const unlisted = page
      .getByRole("button")
      .elements()
      .filter((element) => !listed.includes(element) && !VIEW_ONLY_BUTTONS.some((known) => known.test(nameOf(element))));
    expect(unlisted.map(nameOf)).toEqual([]);
  });

  it("returns keyboard focus to the chat launcher after Escape", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build());
    await renderViewAs("visitor");
    const launcher = button("Ask SkyhaulAI");
    await userEvent.click(launcher);

    await userEvent.keyboard("{Escape}");

    await expect.element(launcher).toHaveFocus();
  });

  it("closes the chat when its simulation stops", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build());
    await renderViewAs("visitor");
    await userEvent.click(button("Ask SkyhaulAI"));
    const drawer = page.getByRole("dialog", { name: "Ask SkyhaulAI" });
    await expect.element(drawer).toBeInTheDocument();

    fake.handlers?.onSandboxUpdated(fakeDb.sandbox.move({ state: "STOPPING" }));

    await expect.element(drawer).not.toBeInTheDocument();
    await expect.element(button("Ask SkyhaulAI")).toBeInTheDocument();
  });

  it("offers the chat to an admin without a simulation and says what it needs", async () => {
    await renderViewAs("admin");

    await userEvent.click(button("Ask SkyhaulAI"));

    await expect.element(page.getByRole("dialog", { name: "Ask SkyhaulAI" })).toMatchTextContent("Start one with New simulation");
  });

  it("gives a visitor the starting screen until their drones fly, then the fleet", async () => {
    fakeDb.sandbox.enable();
    await renderViewAs("visitor");
    await expect.element(page.getByRole("heading", { name: "Starting your simulation" })).toBeInTheDocument();
    await expect.element(page.getByRole("heading", { name: "Live map" })).not.toBeInTheDocument();
    await expect.poll(() => fakeDb.sandbox.current?.state).toBe("STARTING");
    fakeDb.drones.add(droneFaketory.build({ id: `${sandboxFaketory.namespace(1)}-d001`, name: "Sandbox drone 1" }));

    fake.handlers?.onSandboxUpdated(fakeDb.sandbox.move({ state: "RUNNING" }));

    await expect.element(page.getByRole("heading", { name: "Live map" })).toBeInTheDocument();
    await expect.element(button(/Sandbox drone 1/).first()).toBeInTheDocument();
    expect(fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true }]);
  });

  it("replaces the visitor's fleet with the stopped screen when the run ends, and keeps the map to pick on", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 1 }));
    const { pinia } = await renderViewAs("visitor");
    await expect.element(page.getByRole("heading", { name: "Live map" })).toBeInTheDocument();

    fake.handlers?.onSandboxUpdated(fakeDb.sandbox.move({ state: "STOPPED" }));
    await expect.element(page.getByRole("heading", { name: "Simulation stopped" })).toBeInTheDocument();
    await expect.element(page.getByRole("heading", { name: "Live map" })).not.toBeInTheDocument();
    await userEvent.click(button("New simulation"));
    await userEvent.click(page.getByRole("radio", { name: "Pick on the map" }));
    await userEvent.click(button("Place on the map"));

    await expect.element(page.getByText(/Click the map to place drone 1 of 5/)).toBeInTheDocument();
    await expect.element(button("Place at map centre")).toHaveFocus();
    useMapPickStore(pinia).cancel();
    await expect.element(page.getByRole("dialog", { name: "New simulation" })).toBeInTheDocument();
    await expect.element(page.getByRole("heading", { name: "Simulation stopped" })).toBeInTheDocument();
  });

  it("shows an admin their simulation beside the normal fleet, and never starts one", async () => {
    fakeDb.sandbox.enable();
    fakeDb.drones.add(droneFaketory.build({ id: "fleet-d001", name: "Courier" }));

    await renderViewAs("admin");

    await expect.element(page.getByRole("group", { name: "Your simulation" })).toBeInTheDocument();
    await expect.element(page.getByRole("heading", { name: "Live map" })).toBeInTheDocument();
    await expect.element(button(/Courier/).first()).toBeInTheDocument();
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("reads the fleet again when another account takes over the page", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier" }));
    const { pinia } = await renderViewAs("dispatcher");
    await expect.element(button(/Courier/).first()).toBeInTheDocument();
    fakeDb.sessions.start(userFaketory.build({ id: "00000000-0000-4000-8000-000000000002", role: "viewer" }));

    await useAuthStore(pinia).refresh();

    await expect.element(button(/Courier/).first()).toBeInTheDocument();
  });

  it("swaps the right column for the missions, keeps the map, and applies mission.updated", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier" }));
    fakeDb.missions.add(missionFaketory.build({ drone_id: "d1", state: "DISPATCHING" }));
    await renderView();
    await userEvent.click(button("Missions"));
    await expect.element(page.getByRole("button", { name: /Dispatching.*Courier/ })).toBeInTheDocument();
    await expect.element(page.getByRole("heading", { name: "Live map" })).toBeInTheDocument();
    await expect.element(page.getByText("Select a drone", { exact: true })).not.toBeInTheDocument();

    fake.handlers?.onMissionUpdated(fakeDb.missions.move(missionFaketory.build().id, "ACTIVE"));

    await expect.element(page.getByRole("button", { name: /Active.*Courier/ })).toBeInTheDocument();
    await userEvent.click(button("Drone view"));
    await expect.element(page.getByRole("region", { name: "Command log" })).toBeInTheDocument();
  });
});
