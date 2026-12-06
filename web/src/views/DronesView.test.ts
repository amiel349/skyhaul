import { page, userEvent } from "vitest/browser";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { droneFaketory, sandboxFaketory, droneStateEventFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { fake } from "../../tests/fake-socket";
import { fakeDb } from "../../tests/fake-db";
import { droneEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import type { Plugin } from "vue";
import type { Drone, User } from "../api/types";
import { useMissionsStore } from "../stores/missions";
import DronesView from "./DronesView.vue";

// The live socket is the one thing the page reaches outside itself.
vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => fake.reset());

// Renders only the Fleet page (its real table, filters and dialogs) on the app's router.
const render = (role: User["role"] = "admin") => renderComponent(DronesView, { route: "/drones", user: { role } });
/** Plugins install after Pinia and before the page mounts: set the map panel's mission filter there. */
const missionFilter = (patch: Partial<ReturnType<typeof useMissionsStore>["filter"]>): Plugin => ({
  install(app) {
    Object.assign(useMissionsStore(app.config.globalProperties.$pinia).filter, patch);
  },
});
const renderWith = (plugin: Plugin) =>
  renderComponent(DronesView, { route: "/drones", user: { role: "admin" }, plugins: [plugin] });
const button = (name: string) => page.getByRole("button", { name, exact: true });
const checkbox = (name: string) => page.getByRole("checkbox", { name });
const cell = (name: string | RegExp) => page.getByRole("cell", { name, exact: typeof name === "string" });
const confirm = (name: string) => page.getByRole("dialog").getByRole("button", { name, exact: true });

/** Drones of one namespace, so the namespace column stays out of the way. */
const drone = (n: number, over: Partial<Drone> = {}): Drone =>
  droneFaketory.build({ id: `ns-d${n}`, name: `Courier ${n}`, ...over });
const withBattery = (battery_pct: number | null) => liveStateFaketory.build({ battery_pct });

describe("DronesView", () => {
  it("lists a drone's name, id, state and battery, and a dash when it has no mission", async () => {
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ flight_state: "HOVERING", battery_pct: 64 }) }));

    await render();

    await expect.element(page.getByRole("table", { name: "Drones" })).toBeInTheDocument();
    await expect.element(cell("Courier 1")).toBeInTheDocument();
    await expect.element(cell("ns-d1")).toBeInTheDocument();
    await expect.element(cell("HOVERING")).toBeInTheDocument();
    await expect.element(cell("64%")).toBeInTheDocument();
    await expect.element(cell("—")).toBeInTheDocument();
  });

  it("says in words that a drone's link is lost", async () => {
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ link: "LOST" }) }));

    await render();

    await expect.element(cell("FLYING LOST")).toBeInTheDocument();
  });

  it("shows when a drone was last seen, with the exact time as the tooltip", async () => {
    const fiveMinutesAgo = new Date(Date.now() - 5 * 60_000 - 5000).toISOString();
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ last_seen_at: fiveMinutesAgo }) }));

    await render();

    await expect.element(page.getByText("5 min ago")).toHaveAttribute("title", expect.stringMatching(/ UTC$/));
  });

  it("shows the exact last-seen time as text too, not only as a tooltip", async () => {
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ last_seen_at: "2026-01-01T00:00:00Z" }) }));

    await render();

    await expect.element(page.getByText(", 2026-01-01 00:00:00 UTC")).toBeInTheDocument();
  });

  it("shows the title of the drone's live mission", async () => {
    fakeDb.drones.add(drone(1));
    fakeDb.missions.add(missionFaketory.build({ drone_id: "ns-d1", state: "ACTIVE", name: "Roof delivery" }));

    await render();

    await expect.element(cell("Roof delivery")).toBeInTheDocument();
  });

  it("shows the title of the last mission a drone reports when that mission is not live and is held", async () => {
    const id = "00000000-0000-4000-8000-0000000000b9";
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ mission_id: id }) }));
    const mission = missionFaketory.build({ id, drone_id: "ns-d1", state: "ACTIVE", name: "Old run" });
    fakeDb.missions.add(mission);
    await render();
    await expect.element(cell("Old run")).toBeInTheDocument();

    fake.handlers?.onMissionUpdated({ ...mission, state: "COMPLETED" });

    await expect.element(cell("Last: Old run")).toBeInTheDocument();
  });

  it("shows a dash when the mission a drone reports is not held", async () => {
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ mission_id: "00000000-0000-4000-8000-0000000000b8" }) }));

    await render();

    await expect.element(cell("—")).toBeInTheDocument();
  });

  it("shows every drone's live mission although the map panel's mission filter is set to something else", async () => {
    fakeDb.drones.add(drone(1), drone(2));
    fakeDb.missions.add(
      missionFaketory.build({ id: "00000000-0000-4000-8000-0000000000b1", drone_id: "ns-d1", state: "ACTIVE", name: "Roof delivery" }),
      missionFaketory.build({ id: "00000000-0000-4000-8000-0000000000b2", drone_id: "ns-d2", state: "DISPATCHING", name: "Pier run" }),
    );

    await renderWith(missionFilter({ state: "COMPLETED", droneId: "ns-d1" }));

    await expect.element(cell("Roof delivery")).toBeInTheDocument();
    await expect.element(cell("Pier run")).toBeInTheDocument();
  });

  it("shows a Namespace column when the drones come from more than one namespace", async () => {
    fakeDb.drones.add(drone(1), droneFaketory.build({ id: "other-d1", name: "Courier 2" }));

    await render();

    await expect.element(page.getByRole("columnheader", { name: "Namespace" })).toBeInTheDocument();
    await expect.element(cell("other")).toBeInTheDocument();
  });

  it("shows no Namespace column when every drone is in one namespace", async () => {
    fakeDb.drones.add(drone(1), drone(2));

    await render();

    await expect.element(cell("Courier 2")).toBeInTheDocument();
    await expect.element(page.getByRole("columnheader", { name: "Namespace" })).not.toBeInTheDocument();
  });

  it("shows the drone's name as plain text, never as HTML", async () => {
    fakeDb.drones.add(drone(1, { name: "<b>bold</b>" }));

    await render();

    await expect.element(cell("<b>bold</b>")).toBeInTheDocument();
  });

  it("tells a role with a simulation how to get drones, and shows the simulation controls", async () => {
    fakeDb.sandbox.enable();

    await render("visitor");

    await expect
      .element(page.getByText("No drones. Start a simulation with New simulation in the top bar", { exact: true }))
      .toBeInTheDocument();
    await expect.element(button("New simulation")).toBeInTheDocument();
  });

  it("starts the visitor's simulation view on this page", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 2 }));

    await render("visitor");

    await expect.element(page.getByText("Running", { exact: true })).toBeInTheDocument();
  });

  it("says so when there are no drones", async () => {
    await render("viewer");

    await expect.element(page.getByText("No drones", { exact: true })).toBeInTheDocument();
  });

  it("shows an error with Retry when the drones cannot be loaded, and loads them on Retry", async () => {
    fakeDb.drones.add(drone(1));
    worker.use(droneEndpoints.respondWith(500));
    await render();
    await expect.element(page.getByRole("alert")).toMatchTextContent("Could not load the drones");
    worker.resetHandlers();

    await userEvent.click(button("Retry"));

    await expect.element(cell("Courier 1")).toBeInTheDocument();
  });

  it("filters by state", async () => {
    fakeDb.drones.add(
      drone(1, { state: liveStateFaketory.build({ flight_state: "LANDED" }) }),
      drone(2, { state: liveStateFaketory.build({ flight_state: "FLYING" }) }),
    );
    await render();
    await expect.element(cell("Courier 1")).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("State"), "FLYING");

    await expect.element(cell("Courier 1")).not.toBeInTheDocument();
    await expect.element(cell("Courier 2")).toBeInTheDocument();
  });

  it.each([
    ["low", "Courier 1"],
    ["medium", "Courier 2"],
    ["high", "Courier 3"],
    ["unknown", "Courier 4"],
  ])("filters by the %s battery band", async (value, name) => {
    fakeDb.drones.add(
      drone(1, { state: withBattery(19) }),
      drone(2, { state: withBattery(50) }),
      drone(3, { state: withBattery(51) }),
      drone(4, { state: withBattery(null) }),
    );
    await render();
    await expect.element(cell("Courier 1")).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Battery"), value);

    await expect.element(page.getByRole("cell", { name: /^Courier \d$/ })).toHaveLength(1);
    await expect.element(cell(name)).toBeInTheDocument();
  });

  it("searches the name and the id of the loaded drones, without asking the server", async () => {
    fakeDb.drones.add(drone(1, { name: "Alpha" }), drone(2, { name: "Bravo" }));
    await render();
    await expect.element(cell("Bravo")).toBeInTheDocument();

    await userEvent.fill(page.getByLabelText("Search"), "alp");
    await expect.element(cell("Bravo")).not.toBeInTheDocument();
    await expect.element(cell("Alpha")).toBeInTheDocument();
    await userEvent.fill(page.getByLabelText("Search"), "ns-d2");

    await expect.element(cell("Alpha")).not.toBeInTheDocument();
    await expect.element(cell("Bravo")).toBeInTheDocument();
  });

  it("sorts by battery, lowest first", async () => {
    fakeDb.drones.add(drone(1, { state: withBattery(90) }), drone(2, { state: withBattery(10) }));
    await render();
    await expect.element(cell("Courier 1")).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "Battery" }));

    const names = page.getByRole("cell", { name: /^Courier \d$/ }).elements().map((c) => c.textContent?.trim());
    expect(names).toEqual(["Courier 2", "Courier 1"]);
  });

  it("goes back to the first page when a filter changes", async () => {
    fakeDb.drones.add(...Array.from({ length: 12 }, (_, i) => drone(i + 1)));
    await render();
    await userEvent.selectOptions(page.getByLabelText("Rows per page"), "10");
    await userEvent.click(button("Next"));
    await expect.element(page.getByText("11–12 of 12", { exact: true })).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Battery"), "high");

    await expect.element(page.getByText("1–10 of 12", { exact: true })).toBeInTheDocument();
  });

  it("opens the drone on the map from its row", async () => {
    fakeDb.drones.add(drone(1));
    const { router } = await render();

    await userEvent.click(page.getByRole("link", { name: "Open on map: Courier 1" }));

    expect(router.currentRoute.value.fullPath).toBe("/drones/ns-d1");
  });

  it("updates a row from a live drone.state event", async () => {
    fakeDb.drones.add(drone(1, { state: withBattery(80) }));
    await render();
    await expect.element(cell("80%")).toBeInTheDocument();

    fake.handlers?.onDroneState(
      droneStateEventFaketory.build({ drone_id: "ns-d1", state: liveStateFaketory.build({ battery_pct: 12, ts: "2026-01-01T00:01:00.000Z" }) }),
    );

    await expect.element(cell("LOW 12%")).toBeInTheDocument();
  });

  it("opens the live socket, and closes it when the page is left", async () => {
    const { unmount } = await render();
    expect(fake.open).toBe(true);

    unmount();

    expect(fake.open).toBe(false);
  });

  it("asks before deleting, says it removes the drone from the fleet, and deletes on confirm", async () => {
    fakeDb.drones.add(drone(1), drone(2));
    await render();

    await userEvent.click(button("Delete Courier 1"));
    await expect.element(page.getByRole("dialog", { name: "Delete this drone?" })).toMatchTextContent("removed from the fleet");
    await userEvent.click(confirm("Delete"));

    await expect.element(cell("Courier 1")).not.toBeInTheDocument();
    await expect.element(cell("Courier 2")).toBeInTheDocument();
    expect(fakeDb.drones.deleted).toEqual(["ns-d1"]);
  });

  it("keeps the drone when the deletion is cancelled", async () => {
    fakeDb.drones.add(drone(1));
    await render();

    await userEvent.click(button("Delete Courier 1"));
    await userEvent.click(confirm("Cancel"));

    await expect.element(cell("Courier 1")).toBeInTheDocument();
    expect(fakeDb.drones.deleted).toEqual([]);
  });

  it("treats a drone that is already gone as deleted", async () => {
    fakeDb.drones.add(drone(1));
    await render();
    await expect.element(cell("Courier 1")).toBeInTheDocument();
    fakeDb.drones.remove("ns-d1"); // someone else deleted it meanwhile

    await userEvent.click(button("Delete Courier 1"));
    await userEvent.click(confirm("Delete"));

    await expect.element(cell("Courier 1")).not.toBeInTheDocument();
  });

  it("shows why a deletion failed in the row and keeps the drone", async () => {
    fakeDb.drones.add(drone(1));
    worker.use(droneEndpoints.failDeleteOf(["ns-d1"], 403));
    await render();

    await userEvent.click(button("Delete Courier 1"));
    await userEvent.click(confirm("Delete"));

    await expect.element(page.getByRole("alert")).toMatchTextContent("Not allowed");
    await expect.element(cell("Courier 1")).toBeInTheDocument();
  });

  it("shows the server's reason in the row when the deletion is in conflict", async () => {
    fakeDb.drones.add(drone(1));
    worker.use(droneEndpoints.failDeleteOf(["ns-d1"], 409, "Drone has a live mission"));
    await render();

    await userEvent.click(button("Delete Courier 1"));
    await userEvent.click(confirm("Delete"));

    await expect.element(page.getByRole("alert")).toMatchTextContent("Drone has a live mission");
    await expect.element(cell("Courier 1")).toBeInTheDocument();
  });

  it("does not bring a deleted drone back when a late drone.state for it arrives", async () => {
    fakeDb.drones.add(drone(1), drone(2));
    await render();
    await userEvent.click(button("Delete Courier 1"));
    await userEvent.click(confirm("Delete"));
    await expect.element(cell("Courier 1")).not.toBeInTheDocument();

    fake.handlers?.onDroneState(droneStateEventFaketory.build({ drone_id: "ns-d1" }));

    await expect.element(cell("Courier 2")).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "ns-d1" })).not.toBeInTheDocument();
  });

  it("states the count in the confirmation and deletes only the selected drones", async () => {
    fakeDb.drones.add(drone(1), drone(2), drone(3));
    await render();
    await userEvent.click(checkbox("Select Courier 1"));
    await userEvent.click(checkbox("Select Courier 2"));

    await userEvent.click(button("Delete selected"));
    await expect.element(page.getByRole("dialog", { name: "Delete 2 drones?" })).toBeInTheDocument();
    await userEvent.click(confirm("Delete"));

    await expect.element(page.getByText("Deleted 2 drones.")).toBeInTheDocument();
    await expect.element(cell("Courier 3")).toBeInTheDocument();
    expect(fakeDb.drones.deleted.sort()).toEqual(["ns-d1", "ns-d2"]);
  });

  it("deletes nothing when the bulk confirmation is cancelled", async () => {
    fakeDb.drones.add(drone(1));
    await render();
    await userEvent.click(checkbox("Select Courier 1"));

    await userEvent.click(button("Delete selected"));
    await userEvent.click(confirm("Cancel"));

    await expect.element(cell("Courier 1")).toBeInTheDocument();
    expect(fakeDb.drones.deleted).toEqual([]);
  });

  it("keeps the drones that failed selected after a bulk deletion, and says how many failed", async () => {
    fakeDb.drones.add(drone(1), drone(2));
    worker.use(droneEndpoints.failDeleteOf(["ns-d1"], 403));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Delete selected"));
    await userEvent.click(confirm("Delete"));

    await expect.element(page.getByText("Deleted 1 of 2 drones. Could not delete 1: Not allowed.")).toBeInTheDocument();
    await expect.element(page.getByText("1 selected")).toBeInTheDocument();
    await expect.element(checkbox("Select Courier 1")).toBeChecked();
  });

  it("stops a bulk deletion at the first 429 and says how many were not attempted and how long to wait", async () => {
    fakeDb.drones.add(drone(1), drone(2), drone(3));
    worker.use(droneEndpoints.rateLimitDeletesAfter(1, 12));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Delete selected"));
    await userEvent.click(confirm("Delete"));

    await expect
      .element(page.getByText("Deleted 1 of 3 drones. Stopped at the rate limit: 2 not attempted. Wait 12 s."))
      .toBeInTheDocument();
    expect(fakeDb.drones.deleted).toHaveLength(2); // the one that went through and the one refused; the last was never sent
  });

  it.each<User["role"]>(["dispatcher", "viewer", "visitor"])("offers no delete or selection to a %s", async (role) => {
    fakeDb.drones.add(drone(1));

    await render(role);

    await expect.element(cell("Courier 1")).toBeInTheDocument();
    await expect.element(button("Delete Courier 1")).not.toBeInTheDocument();
    await expect.element(checkbox("Select all rows on this page")).not.toBeInTheDocument();
    await expect.element(page.getByRole("link", { name: "Open on map: Courier 1" })).toBeInTheDocument();
  });
});
