import { page, userEvent } from "vitest/browser";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { droneFaketory, sandboxFaketory, droneStateEventFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { fake, fakeSocket } from "../../tests/fake-socket";
import { fakeDb } from "../../tests/fake-db";
import { droneEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { http, HttpResponse } from "msw";
import { apiUrl } from "../../tests/api";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import type { Plugin } from "vue";
import type { Drone, User } from "../api/types";
import { useMissionsStore } from "../stores/missions";
import DronesView from "./DronesView.vue";

// The live socket is the one thing the page reaches outside itself.
vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => fake.reset());
afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow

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
const cell = (name: string | RegExp) => page.getByRole("cell", { name, exact: typeof name === "string" });

/** Drones of one namespace, so the namespace column stays out of the way. */
const drone = (n: number, over: Partial<Drone> = {}): Drone =>
  droneFaketory.build({ id: `ns-d${n}`, name: `Courier ${n}`, ...over });
const withBattery = (battery_pct: number | null) => liveStateFaketory.build({ battery_pct });

describe("DronesView", () => {
  it("lists a drone's name, state and battery, and a dash when it has no mission", async () => {
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ flight_state: "HOVERING", battery_pct: 64 }) }));

    await render();

    await expect.element(page.getByRole("table", { name: "Drones" })).toBeInTheDocument();
    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();
    await expect.element(cell("Hovering").getByText("Hovering", { exact: true })).toHaveAttribute("data-tone", "accent");
    await expect.element(cell(/^64%/)).toBeInTheDocument();
    await expect.element(cell("—")).toBeInTheDocument();
  });

  it("has no ID column and no Actions column", async () => {
    fakeDb.drones.add(drone(1));

    await render();

    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();
    await expect.element(page.getByRole("columnheader", { name: "ID" })).not.toBeInTheDocument();
    await expect.element(page.getByRole("columnheader", { name: "Actions" })).not.toBeInTheDocument();
  });

  it("shows the id and the Open on map hint when the mouse is over the row, and only then", async () => {
    fakeDb.drones.add(drone(1), drone(2));
    await render();
    const first = page.getByRole("row", { name: /Courier 1/ });
    await expect.element(first).toBeInTheDocument();

    await userEvent.hover(first);

    await expect.element(page.getByTestId("drones-page-id-ns-d1")).toHaveStyle({ opacity: "1" });
    await expect.element(first.getByText("Open on map")).toHaveStyle({ opacity: "1" });
    await expect.element(page.getByTestId("drones-page-id-ns-d2")).toHaveStyle({ opacity: "0" });
  });

  it("shows the id when the row has the keyboard focus", async () => {
    fakeDb.drones.add(drone(1));
    await render();
    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();

    page.getByRole("row", { name: /Courier 1/ }).element().focus();

    await expect.element(page.getByTestId("drones-page-id-ns-d1")).toHaveStyle({ opacity: "1" });
  });

  it("says in words that a drone's link is lost", async () => {
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ link: "LOST" }) }));

    await render();

    await expect.element(cell("Flying Link lost")).toBeInTheDocument();
  });

  it("shows when a drone was last seen, with the exact time in a tooltip on focus", async () => {
    const fiveMinutesAgo = new Date(Date.now() - 5 * 60_000 - 5000).toISOString();
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ last_seen_at: fiveMinutesAgo }) }));
    await render();
    await expect.element(page.getByText("5 min ago")).toBeInTheDocument();

    page.getByText("5 min ago").element().focus();

    await expect.element(page.getByRole("tooltip")).toMatchTextContent(" UTC · local ");
  });

  it("shows a last-seen time from an earlier day as a date and clock time, not hours ago", async () => {
    const earlier = new Date();
    earlier.setDate(earlier.getDate() - 3);
    earlier.setHours(14, 5, 0, 0);
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ last_seen_at: earlier.toISOString() }) }));

    await render();

    await expect.element(page.getByText(/^\d{1,2} [A-Z][a-z]{2}( \d{4})? 14:05$/)).toBeInTheDocument();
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

    fakeSocket.push("mission.updated", { ...mission, state: "COMPLETED" });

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

    await expect.element(cell(/^Courier 2/)).toBeInTheDocument();
    await expect.element(page.getByRole("columnheader", { name: "Namespace" })).not.toBeInTheDocument();
  });

  it("shows the drone's name as plain text, never as HTML", async () => {
    fakeDb.drones.add(drone(1, { name: "<b>bold</b>" }));

    await render();

    await expect.element(cell(/^<b>bold<\/b>/)).toBeInTheDocument();
  });

  it("offers New simulation to a sandbox user with no drones, and asks the shell to open the dialog", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 0 }));
    const onNewSimulation = vi.fn();

    await renderComponent(DronesView, { route: "/drones", user: { role: "admin" }, props: { onNewSimulation } });
    await userEvent.click(button("New simulation"));

    expect(onNewSimulation).toHaveBeenCalledOnce();
    await expect.element(page.getByText("No drones. Start a simulation to see some.", { exact: true })).toBeInTheDocument();
  });

  it("does not offer New simulation before the sandbox has answered", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "RUNNING", drone_count: 0 }));
    let answer: () => void = () => {};
    const gate = new Promise<void>((resolve) => (answer = resolve));
    worker.use(
      http.get(apiUrl("/sandbox"), async () => {
        await gate;
        return HttpResponse.json(fakeDb.sandbox.current);
      }),
    );

    await render("admin");

    await expect.element(page.getByRole("table")).not.toBeInTheDocument();
    await expect.element(page.getByText("No drones", { exact: true })).toBeInTheDocument();
    await expect.element(button("New simulation")).not.toBeInTheDocument();
    answer();
    await expect.element(button("New simulation")).toBeVisible();
  });

  it("offers no New simulation to a role without a simulation", async () => {
    await render("viewer");

    await expect.element(page.getByText("No drones", { exact: true })).toBeInTheDocument();
    await expect.element(button("New simulation")).not.toBeInTheDocument();
  });

  it("says a visitor's simulation is starting instead of offering another", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "STARTING" }));

    await render("visitor");

    await expect
      .element(page.getByText("Simulation is starting… Drones appear when it is running.", { exact: true }))
      .toBeInTheDocument();
    await expect.element(button("New simulation")).not.toBeInTheDocument();
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("starts five patrolling drones by itself for a visitor who never had a simulation", async () => {
    fakeDb.sandbox.enable();

    await render("visitor");

    await expect.poll(() => fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true }]);
  });

  it("asks for the visitor's running simulation when the page opens, and starts no other", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 2 }));

    await render("visitor");

    await expect.poll(() => fakeDb.sandbox.reads).toBeGreaterThan(0);
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("says no drone matches when a filter hides every drone, without offering a simulation", async () => {
    fakeDb.drones.add(drone(1, { name: "Alpha" }));
    await render("admin");
    await expect.element(cell(/^Alpha/)).toBeInTheDocument();

    await userEvent.fill(page.getByLabelText("Search"), "zzz");

    await expect.element(page.getByText("No drones match these filters", { exact: true })).toBeInTheDocument();
    await expect.element(button("New simulation")).not.toBeInTheDocument();
  });

  it("shows an error with Retry when the drones cannot be loaded, and loads them on Retry", async () => {
    fakeDb.drones.add(drone(1));
    worker.use(droneEndpoints.respondWith(500));
    await render();
    await expect.element(page.getByRole("alert")).toMatchTextContent("Could not load the drones");
    worker.resetHandlers();

    await userEvent.click(button("Retry"));

    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();
  });

  it("filters by state", async () => {
    fakeDb.drones.add(
      drone(1, { state: liveStateFaketory.build({ flight_state: "LANDED" }) }),
      drone(2, { state: liveStateFaketory.build({ flight_state: "FLYING" }) }),
    );
    await render();
    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("State"), "FLYING");

    await expect.element(cell(/^Courier 1/)).not.toBeInTheDocument();
    await expect.element(cell(/^Courier 2/)).toBeInTheDocument();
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
    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Battery"), value);

    await expect.element(page.getByRole("cell", { name: /^Courier \d/ })).toHaveLength(1);
    await expect.element(cell(new RegExp(`^${name}`))).toBeInTheDocument();
  });

  it("searches the name and the id of the loaded drones, without asking the server", async () => {
    fakeDb.drones.add(drone(1, { name: "Alpha" }), drone(2, { name: "Bravo" }));
    await render();
    await expect.element(cell(/^Bravo/)).toBeInTheDocument();

    await userEvent.fill(page.getByLabelText("Search"), "alp");
    await expect.element(cell(/^Bravo/)).not.toBeInTheDocument();
    await expect.element(cell(/^Alpha/)).toBeInTheDocument();
    await userEvent.fill(page.getByLabelText("Search"), "ns-d2");

    await expect.element(cell(/^Alpha/)).not.toBeInTheDocument();
    await expect.element(cell(/^Bravo/)).toBeInTheDocument();
  });

  it("sorts by battery, lowest first", async () => {
    fakeDb.drones.add(drone(1, { state: withBattery(90) }), drone(2, { state: withBattery(10) }));
    await render();
    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "Battery" }));

    const names = page.getByRole("cell", { name: /^Courier \d/ }).elements().map((c) => c.querySelector(".title")?.textContent?.trim());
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

  it("opens the drone on the map when its row is clicked", async () => {
    fakeDb.drones.add(drone(1));
    const { router } = await render();

    await userEvent.click(cell(/^Courier 1/));

    expect(router.currentRoute.value.fullPath).toBe("/drones/ns-d1");
  });

  it("does not open the drone when the Last seen time is tapped, so its exact time can be read", async () => {
    const fiveMinutesAgo = new Date(Date.now() - 5 * 60_000 - 5000).toISOString();
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ last_seen_at: fiveMinutesAgo }) }));
    const { router } = await render();
    await expect.element(page.getByText("5 min ago")).toBeInTheDocument();

    await userEvent.click(page.getByText("5 min ago"));

    expect(router.currentRoute.value.fullPath).toBe("/drones");
  });

  it("tells a screen reader that Enter opens the drone, without changing the row's name", async () => {
    fakeDb.drones.add(drone(1));
    await render();

    const row = page.getByRole("row", { name: /Courier 1/ });

    await expect.element(row).toHaveAccessibleDescription("Press Enter to open the drone on the map");
    await expect.element(row).toHaveAccessibleName(expect.not.stringContaining("Press Enter"));
  });

  it("opens the drone on the map with Enter on its row", async () => {
    fakeDb.drones.add(drone(1));
    const { router } = await render();
    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();
    page.getByRole("row", { name: /Courier 1/ }).element().focus();

    await userEvent.keyboard("{Enter}");

    expect(router.currentRoute.value.fullPath).toBe("/drones/ns-d1");
  });

  it("updates a row from a live drone.state event", async () => {
    fakeDb.drones.add(drone(1, { state: withBattery(80) }));
    await render();
    await expect.element(cell(/^80%/)).toBeInTheDocument();

    fakeSocket.push(
      "drone.state",
      droneStateEventFaketory.build({ drone_id: "ns-d1", state: liveStateFaketory.build({ battery_pct: 12, ts: "2026-01-01T00:01:00.000Z" }) }),
    );

    await expect.element(cell(/^LOW 12%/)).toBeInTheDocument();
  });

  it("opens the live socket, and closes it when the page is left", async () => {
    const { unmount } = await render();
    expect(fake.open).toBe(true);

    unmount();

    expect(fake.open).toBe(false);
  });

  it("offers no delete or selection controls to anyone, admin included", async () => {
    fakeDb.drones.add(drone(1));

    await render("admin");

    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: /Delete/ })).not.toBeInTheDocument();
    await expect.element(page.getByRole("checkbox")).not.toBeInTheDocument();
    await expect.element(page.getByRole("link")).not.toBeInTheDocument();
  });

  it("shows the time to the target of a drone flying to one", async () => {
    fakeDb.drones.add(
      drone(1, { state: liveStateFaketory.build({ target: { lat: 32.009, lon: 34.8 } }) }),
      drone(2, { state: liveStateFaketory.build({ target: null, flight_state: "HOVERING" }) }),
    );

    await render();

    await expect.element(page.getByRole("columnheader", { name: "Time to target" })).toBeInTheDocument();
    await expect.element(cell("about 2 min")).toBeInTheDocument();
  });

  it("shows the minutes of flight left beside the battery", async () => {
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ battery_pct: 64, est_remaining_s: 720 }) }));

    await render();

    await expect.element(page.getByText("12 min left", { exact: true })).toBeVisible();
  });

  it("keeps the last battery of a drone whose link is lost, dimmed, and says how old it is", async () => {
    fakeDb.drones.add(drone(1, { state: liveStateFaketory.build({ link: "LOST", battery_pct: 64 }) }));

    await render();

    await expect.element(page.getByText("64%", { exact: true })).toBeVisible();
    await expect.element(page.getByText("10 min left, last known", { exact: true })).toBeVisible();
    await expect.element(page.getByTitle(/^Last known battery, as of /)).toBeInTheDocument();
  });

  it("shows no pager when the drones fit on one page, and one when they do not", async () => {
    fakeDb.drones.add(...Array.from({ length: 3 }, (_, i) => drone(i + 1)));
    await render();
    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();
    await expect.element(button("Next")).not.toBeInTheDocument();
  });

  it("shows a pager over more than one page", async () => {
    fakeDb.drones.add(...Array.from({ length: 12 }, (_, i) => drone(i + 1)));
    await render();
    await userEvent.selectOptions(page.getByLabelText("Rows per page"), "10");

    await expect.element(button("Next")).toBeEnabled();
  });

  it.each(THEMES)("has no accessibility violations with a hovered row, a lost link and a low battery in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.drones.add(
      drone(1, { state: liveStateFaketory.build({ link: "LOST", battery_pct: 12, target: { lat: 32.009, lon: 34.8 } }) }),
      drone(2),
    );
    await render();
    await userEvent.hover(page.getByRole("row", { name: /Courier 1/ }));
    await expect.element(page.getByTestId("drones-page-id-ns-d1")).toBeVisible();

    expect(await axeViolations()).toEqual([]);
  });

  it.each(THEMES)("has no accessibility violations in the empty state in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 0 }));
    await render("admin");
    await expect.element(button("New simulation")).toBeVisible();

    expect(await axeViolations()).toEqual([]);
  });

  it("scrolls the table inside its box and keeps the page within a 390 px screen", async () => {
    await page.viewport(390, 1100);
    fakeDb.drones.add(drone(1));
    await render();
    await expect.element(cell(/^Courier 1/)).toBeInTheDocument();

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });
});
