import { page, userEvent } from "vitest/browser";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { droneFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { fake, fakeSocket } from "../../tests/fake-socket";
import { fakeDb } from "../../tests/fake-db";
import { missionEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import type { User } from "../api/types";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMissionsStore } from "../stores/missions";
import MissionsView from "./MissionsView.vue";

// The live socket is the one thing the page reaches outside itself.
vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => fake.reset());
afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow

const M1 = "00000000-0000-4000-8000-0000000000c1";
const M2 = "00000000-0000-4000-8000-0000000000c2";
const M3 = "00000000-0000-4000-8000-0000000000c3";

const planned = (id: string, name: string | null, over = {}) => missionFaketory.build({ id, name, state: "PLANNED", ...over });
const live = (id: string, name: string, over = {}) =>
  missionFaketory.build({ id, name, state: "ACTIVE", progress_pct: 40, waypoint_index: 1, ...over });
const finished = (id: string, name: string, over = {}) =>
  missionFaketory.build({ id, name, state: "COMPLETED", progress_pct: 100, ...over });

// Renders only the Missions page (its real table, filters and dialogs) on the app's router.
const render = (role: User["role"] = "dispatcher") => renderComponent(MissionsView, { route: "/missions", user: { role } });
const button = (name: string) => page.getByRole("button", { name, exact: true });
const checkbox = (name: string) => page.getByRole("checkbox", { name });
const cell = (name: string) => page.getByRole("cell", { name, exact: true });
const confirm = () => page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true });
const menu = (title: string) => page.getByRole("button", { name: `More actions for ${title}` });
const item = (name: string | RegExp) => page.getByRole("menuitem", { name });
/** Open a row's ⋯ menu and pick an action (Delete's name carries its reason when it is off). */
async function choose(title: string, action: "Open on map" | "Rename" | "Delete"): Promise<void> {
  await userEvent.click(menu(title));
  await userEvent.click(item(new RegExp(`^${action}`)));
}
/** A time this many minutes before now, so the relative text is stable. */
const minutesAgo = (minutes: number): string => new Date(Date.now() - minutes * 60_000).toISOString();

describe("MissionsView", () => {
  it("lists the title, drone name, state and progress of a mission with one When column", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
    fakeDb.missions.add(finished(M1, "Roof delivery", { started_at: minutesAgo(9), ended_at: minutesAgo(4) }));

    await render();

    await expect.element(page.getByRole("table", { name: "Missions" })).toBeInTheDocument();
    await expect.element(cell("Roof delivery")).toBeInTheDocument();
    await expect.element(cell("Courier 1")).toBeInTheDocument();
    await expect.element(cell("Completed")).toBeInTheDocument();
    await expect.element(cell("100%")).toBeInTheDocument();
    await expect.element(cell("Ended 4 min ago")).toBeInTheDocument();
    for (const gone of ["Created", "Started"]) {
      await expect.element(page.getByRole("columnheader", { name: gone })).not.toBeInTheDocument();
    }
    await expect.element(page.getByRole("columnheader", { name: "When" })).toBeInTheDocument();
  });

  it("puts New mission as the primary link button beside the title", async () => {
    await render();

    const link = page.getByRole("link", { name: "New mission" });
    await expect.element(link).toHaveAttribute("href", "/?plan=new");
    const title = page.getByRole("heading", { name: "Missions", level: 1 }).element().getBoundingClientRect();
    const box = link.element().getBoundingClientRect();
    expect(box.top).toBeLessThan(title.bottom);
    expect(box.bottom).toBeGreaterThan(title.top);
  });

  it("leaves no gap for an empty notice and keeps its live region in the page", async () => {
    await render();

    const notice = page.getByTestId("missions-page-notice");
    await expect.element(notice).toHaveAttribute("role", "status");
    // The header row above it and the table below it are one page gap (12 px) apart, as if it were not there.
    const header = notice.element().previousElementSibling!.getBoundingClientRect();
    const table = notice.element().nextElementSibling!.getBoundingClientRect();
    expect(table.top - header.bottom).toBe(12);
  });

  it("draws a mission name in the shared link colour", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    await render();

    const link = page.getByRole("link", { name: "Roof delivery" });
    const probe = document.body.appendChild(Object.assign(document.createElement("span"), { style: "color: var(--link)" }));
    onTestFinished(() => probe.remove());
    await expect.element(link).toHaveStyle({ color: getComputedStyle(probe).color });
  });

  it("says Created for a plan and Started for a live mission in the When column", async () => {
    fakeDb.missions.add(
      planned(M1, "Plan A", { created_at: minutesAgo(30) }),
      live(M2, "Run B", { started_at: minutesAgo(3) }),
    );

    await render();

    await expect.element(cell("Created 30 min ago")).toBeInTheDocument();
    await expect.element(cell("Started 3 min ago")).toBeInTheDocument();
  });

  it("shows the exact time in UTC and local in a tooltip that keyboard focus reaches", async () => {
    fakeDb.missions.add(live(M1, "Run A", { started_at: "2026-03-04T05:06:07Z" }));
    await render();
    await expect.element(cell("Run A")).toBeInTheDocument();

    page.getByRole("cell", { name: /^Started/ }).getByRole("time").element().focus();

    await expect.element(page.getByRole("tooltip")).toMatchTextContent(/2026-03-04 05:06:07 UTC · local/);
  });

  it("shows a dash for a mission that has not started and has no progress", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));

    await render();

    await expect.element(page.getByRole("cell", { name: "—" }).first()).toBeInTheDocument();
    await expect.element(cell("100%")).not.toBeInTheDocument();
  });

  it("titles a mission with no name by its drone and its number of stops, not by coordinates", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Sandbox drone 5" }));
    fakeDb.missions.add(planned(M1, null, { waypoints: missionFaketory.waypoints(12) }));

    await render();

    await expect.element(page.getByRole("cell", { name: "Sandbox drone 5 · 12 stops", exact: true }).first()).toBeInTheDocument();
  });

  it("shows the mission name as plain text, never as HTML", async () => {
    fakeDb.missions.add(planned(M1, "<b>bold</b>"));

    await render();

    await expect.element(cell("<b>bold</b>")).toBeInTheDocument();
  });

  it("shows every state, not only the live ones", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"), live(M2, "Run B"), finished(M3, "Done C"));

    await render();

    await expect.element(cell("Plan A")).toBeInTheDocument();
    await expect.element(cell("Run B")).toBeInTheDocument();
    await expect.element(cell("Done C")).toBeInTheDocument();
  });

  it("says so when there are no missions", async () => {
    await render();

    await expect.element(page.getByText("No missions", { exact: true })).toBeInTheDocument();
  });

  it("shows an error with Retry when the missions cannot be loaded, and loads them on Retry", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    worker.use(missionEndpoints.failListWith(500));
    await render();
    await expect.element(page.getByRole("alert")).toMatchTextContent("Could not load the missions");
    worker.resetHandlers();

    await userEvent.click(button("Retry"));

    await expect.element(cell("Roof delivery")).toBeInTheDocument();
  });

  it("filters by state, and asks the server for that state", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"), finished(M2, "Done B"));
    await render();
    await expect.element(cell("Plan A")).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("State"), "COMPLETED");

    await expect.element(cell("Plan A")).not.toBeInTheDocument();
    await expect.element(cell("Done B")).toBeInTheDocument();
    await vi.waitFor(() => expect(fakeDb.missions.listed.at(-1)?.get("state")).toBe("COMPLETED"));
  });

  it("filters by drone, choosing from the known drones", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }), droneFaketory.build({ id: "d2", name: "Courier 2" }));
    fakeDb.missions.add(planned(M1, "Plan A", { drone_id: "d1" }), planned(M2, "Plan B", { drone_id: "d2" }));
    await render();
    await expect.element(cell("Plan B")).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Drone"), "d2");

    await expect.element(cell("Plan A")).not.toBeInTheDocument();
    await expect.element(cell("Plan B")).toBeInTheDocument();
  });

  it("searches the title and the drone name of the loaded missions, without asking the server", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }), droneFaketory.build({ id: "d2", name: "Heron" }));
    fakeDb.missions.add(planned(M1, "Roof delivery", { drone_id: "d1" }), planned(M2, "Pier run", { drone_id: "d2" }));
    await render();
    await expect.element(cell("Pier run")).toBeInTheDocument();
    const requests = fakeDb.missions.listed.length;

    await userEvent.fill(page.getByLabelText("Search"), "heron");

    await expect.element(cell("Roof delivery")).not.toBeInTheDocument();
    await expect.element(cell("Pier run")).toBeInTheDocument();
    expect(fakeDb.missions.listed).toHaveLength(requests);
  });

  it("shows the newest mission first", async () => {
    fakeDb.missions.add(
      planned(M1, "Older", { created_at: "2026-01-01T00:00:00Z" }),
      planned(M2, "Newer", { created_at: "2026-01-02T00:00:00Z" }),
    );
    await render();
    await expect.element(cell("Older")).toBeInTheDocument();

    const titles = page.getByRole("cell", { name: /^(Older|Newer)$/ }).elements().map((c) => c.textContent?.trim());

    expect(titles).toEqual(["Newer", "Older"]);
  });

  it("opens the page of the mission's drone from Open on map in the row's menu", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery", { drone_id: "d1" }));
    fakeDb.drones.add(droneFaketory.build({ id: "d1" }));
    const { router } = await render();

    await choose("Roof delivery", "Open on map");

    await expect.poll(() => router.currentRoute.value.fullPath).toBe(`/drones/d1?mission=${M1}`);
  });

  it("launches a planned mission from its row", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    await render();

    await userEvent.click(button("Launch Roof delivery"));

    await expect.element(cell("Dispatching")).toBeInTheDocument();
    expect(fakeDb.missions.requests).toMatchObject([{ action: "start", id: M1 }]);

    fakeSocket.push("mission.updated", fakeDb.missions.move(M1, "ACTIVE"));
    await expect.element(cell("Active")).toBeInTheDocument();
  });

  it("offers Launch only on planned missions", async () => {
    fakeDb.missions.add(live(M1, "Run A"), finished(M2, "Done B"));

    await render();

    await expect.element(cell("Run A")).toBeInTheDocument();
    await expect.element(button("Launch Run A")).not.toBeInTheDocument();
    await expect.element(button("Launch Done B")).not.toBeInTheDocument();
  });

  it("disables Launch and says why when the drone's battery is too low", async () => {
    fakeDb.drones.add(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ flight_state: "LANDED", battery_pct: 12 }) }),
    );
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    const { pinia } = await render();
    await useFleetStore(pinia).loadAll();
    // The fake socket never reports its state, and the reasons only apply on a live link.
    useConnectionStore(pinia).set("live");

    await expect.element(button("Launch Roof delivery")).toHaveAttribute("aria-disabled", "true");
    await expect
      .element(button("Launch Roof delivery"))
      .toHaveAccessibleDescription("Launch is unavailable: Battery below 15%.");
    await userEvent.click(button("Launch Roof delivery"), { force: true });
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("shows why a launch failed and keeps the row planned", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    worker.use(missionEndpoints.respondWith("start", 403));
    await render();

    await userEvent.click(button("Launch Roof delivery"));

    await expect.element(page.getByRole("alert")).toMatchTextContent("Not allowed");
    await expect.element(cell("Planned")).toBeInTheDocument();
  });

  it("asks before deleting a planned mission and says it has not been launched", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    await render();

    await choose("Roof delivery", "Delete");

    await expect.element(page.getByRole("dialog", { name: "Delete the mission?" })).toBeInTheDocument();
    await expect.element(page.getByRole("dialog")).toMatchTextContent("has not been launched");
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("deletes a finished mission on confirm, saying it is finished and its history is hidden", async () => {
    fakeDb.missions.add(finished(M1, "Done A"));
    await render();

    await choose("Done A", "Delete");
    await expect.element(page.getByRole("dialog")).toMatchTextContent("is finished");
    await userEvent.click(confirm());

    await expect.element(cell("Done A")).not.toBeInTheDocument();
    expect(fakeDb.missions.requests).toMatchObject([{ action: "remove", id: M1 }]);
  });

  it("keeps the mission when the deletion is cancelled", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    await render();

    await choose("Roof delivery", "Delete");
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Cancel" }));

    await expect.element(cell("Roof delivery")).toBeInTheDocument();
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("shows why a deletion failed and keeps the row", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    worker.use(missionEndpoints.respondWith("remove", 403));
    await render();

    await choose("Roof delivery", "Delete");
    await userEvent.click(confirm());

    await expect.element(page.getByRole("alert")).toMatchTextContent("Not allowed");
    await expect.element(cell("Roof delivery")).toBeInTheDocument();
  });

  it("keeps the abort-first sentence out of the rows and shows it inside the disabled Delete of the menu", async () => {
    fakeDb.missions.add(live(M1, "Run A"), live(M2, "Run B"));
    await render();
    await expect.element(cell("Run A")).toBeInTheDocument();
    // The locked checkbox's reason is a tooltip: in the page, shown only on hover or focus.
    const shown = () => page.getByText(/Abort the mission before deleting it/).elements().filter((el) => getComputedStyle(el).display !== "none");
    expect(shown()).toEqual([]);

    await userEvent.click(menu("Run A"));

    await expect.element(item(/^Delete/)).toHaveAttribute("aria-disabled", "true");
    await expect.element(item(/^Delete/)).toMatchTextContent("Abort the mission before deleting it");
    expect(shown()).toHaveLength(1);
  });

  it("ignores a click on the disabled Delete of a live mission", async () => {
    fakeDb.missions.add(live(M1, "Run A"));
    await render();
    await userEvent.click(menu("Run A"));

    // Playwright waits for an enabled element, and aria-disabled is not "disabled": force the click through.
    await userEvent.click(item(/^Delete/), { force: true });

    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("renames a mission from its menu in a dialog with the name field focused", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));
    await render();

    await userEvent.click(menu("Roof delivery"));
    await userEvent.click(item("Rename"));
    await expect.element(page.getByRole("textbox", { name: "Mission name" })).toHaveFocus();
    await userEvent.fill(page.getByRole("textbox", { name: "Mission name" }), "Pier run");
    await userEvent.click(button("Save name"));

    await expect.element(cell("Pier run")).toBeInTheDocument();
    expect(fakeDb.missions.requests).toMatchObject([{ action: "rename", id: M1, body: { name: "Pier run" } }]);
  });

  it("disables the confirm button and says the mission is live when it goes live while the dialog is open", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await choose("Plan A", "Delete");

    fakeSocket.push("mission.updated", live(M1, "Plan A"));

    await expect.element(confirm()).toBeDisabled();
    await expect.element(page.getByRole("dialog")).toMatchTextContent("is live");
  });

  it("closes the dialog and says so when someone else removed the mission meanwhile", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await choose("Plan A", "Delete");

    fakeSocket.push("mission.removed", { id: M1, drone_id: "d1" });

    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    await expect.element(page.getByText("This mission was already removed")).toBeInTheDocument();
  });

  it("disables Launch on a row while its delete is in flight", async () => {
    let release = (): void => {};
    worker.use(missionEndpoints.holdBack("remove", new Promise<void>((resolve) => (release = resolve))));
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await choose("Plan A", "Delete");

    await userEvent.click(confirm());

    await expect.element(button("Launch Plan A")).toBeDisabled();
    release();
  });

  it("moves the focus to the page heading after a single delete", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await choose("Plan A", "Delete");

    await userEvent.click(confirm());

    await expect.element(page.getByRole("heading", { name: "Missions" })).toHaveFocus();
  });

  it("moves the focus to the page heading when someone else removed the mission meanwhile", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await choose("Plan A", "Delete");

    fakeSocket.push("mission.removed", { id: M1, drone_id: "d1" });

    await expect.element(page.getByRole("heading", { name: "Missions" })).toHaveFocus();
  });

  it("moves the focus to the page heading after a bulk delete", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await userEvent.click(checkbox("Select Plan A"));
    await userEvent.click(button("Delete selected"));

    await userEvent.click(confirm());

    await expect.element(page.getByRole("heading", { name: "Missions" })).toHaveFocus();
  });

  it("disables the header checkbox and says why when every mission on the page is live", async () => {
    fakeDb.missions.add(live(M1, "Run A"), live(M2, "Run B"));

    await render();

    const all = checkbox("Select all rows on this page");
    await expect.element(all).toBeDisabled();
    await expect.element(all).toHaveAccessibleDescription("No row on this page can be selected");
  });

  it("says in the bulk confirmation how many waiting plans have their launch cancelled", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    fakeDb.missions.add(live(M1, "Old run"), planned(M3, "Other plan", { drone_id: "d2" }));
    const { pinia } = await render();
    await useFleetStore(pinia).loadAll();
    // Only a live mission the page shows can be replaced; before the list arrives, the plan would be a plain one.
    await expect.element(cell("Old run")).toBeInTheDocument();
    const saved = await useMissionsStore(pinia).replaceLive("d1", M1, missionFaketory.waypoints(1), "New run");
    if (!saved?.ok) throw new Error("the plan was not saved");
    await expect.element(cell("New run")).toBeInTheDocument();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Delete selected"));

    await expect.element(page.getByRole("dialog")).toMatchTextContent("1 of them is a plan waiting to launch when its drone lands");
  });

  it("shows no waiting-plan note in the bulk confirmation when no plan waits", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await userEvent.click(checkbox("Select Plan A"));

    await userEvent.click(button("Delete selected"));

    await expect.element(page.getByRole("dialog", { name: "Delete 1 mission?" })).toBeInTheDocument();
    await expect.element(page.getByText(/waiting to launch/)).not.toBeInTheDocument();
  });

  it("shows the server's rows again after the socket reconnects", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"), live(M2, "Run B"));
    await render();
    await expect.element(cell("Plan A")).toBeInTheDocument();
    fakeSocket.connect();
    fakeDb.missions.missions.delete(M1);
    fakeDb.missions.move(M2, "ABORTED");

    fakeSocket.connect();

    await expect.element(cell("Plan A")).not.toBeInTheDocument();
    await expect.element(cell("Aborted")).toBeInTheDocument();
    await userEvent.click(menu("Run B"));
    await expect.element(item(/^Delete/)).not.toHaveAttribute("aria-disabled");
  });

  it("does not let a live mission be selected, and says why", async () => {
    fakeDb.missions.add(live(M1, "Run A"));

    await render();

    await expect.element(checkbox("Select Run A")).toHaveAttribute("aria-disabled", "true");
    await expect.element(checkbox("Select Run A")).toHaveAccessibleDescription("Abort the mission before deleting it for Run A");
  });

  it("shows the reason of a locked checkbox when it takes the keyboard focus, and a click does not check it", async () => {
    fakeDb.missions.add(live(M1, "Run A"));
    await render();
    await expect.element(cell("Run A")).toBeInTheDocument();

    checkbox("Select Run A").element().focus();

    await expect.element(checkbox("Select Run A")).toHaveFocus();
    await expect.element(page.getByRole("tooltip")).toHaveTextContent("Abort the mission before deleting it for Run A");
    await userEvent.click(checkbox("Select Run A"), { force: true });
    await expect.element(checkbox("Select Run A")).not.toBeChecked();
    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("replaces the filter row with the bulk bar while rows are selected, and brings the filters back after", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await expect.element(page.getByLabelText("Search")).toBeInTheDocument();

    await userEvent.click(checkbox("Select Plan A"));

    await expect.element(page.getByRole("region", { name: "Bulk actions" })).toBeInTheDocument();
    await expect.element(page.getByLabelText("Search")).not.toBeInTheDocument();
    await userEvent.click(button("Clear selection"));
    await expect.element(page.getByLabelText("Search")).toBeInTheDocument();
  });

  it("leaves live missions out of the selection made with the header checkbox", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"), live(M2, "Run B"), finished(M3, "Done C"));
    await render();
    await expect.element(cell("Run B")).toBeInTheDocument();

    await userEvent.click(checkbox("Select all rows on this page"));

    await expect.element(page.getByText("2 selected")).toBeInTheDocument();
    await expect.element(checkbox("Select Run B")).not.toBeChecked();
  });

  it("states the count in the confirmation and deletes only the selected missions", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"), finished(M2, "Done B"), planned(M3, "Plan C"));
    await render();
    await userEvent.click(checkbox("Select Plan A"));
    await userEvent.click(checkbox("Select Done B"));

    await userEvent.click(button("Delete selected"));
    await expect.element(page.getByRole("dialog", { name: "Delete 2 missions?" })).toBeInTheDocument();
    await userEvent.click(confirm());

    await expect.element(page.getByText("Deleted 2 missions.")).toBeInTheDocument();
    await expect.element(cell("Plan C")).toBeInTheDocument();
    await expect.element(cell("Plan A")).not.toBeInTheDocument();
    await expect.element(cell("Done B")).not.toBeInTheDocument();
    expect(fakeDb.missions.requests.map((r) => r.id).sort()).toEqual([M1, M2]);
  });

  it("deletes nothing when the bulk confirmation is cancelled", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await userEvent.click(checkbox("Select Plan A"));

    await userEvent.click(button("Delete selected"));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Cancel" }));

    await expect.element(cell("Plan A")).toBeInTheDocument();
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("skips a mission that went live after it was selected, without sending its deletion", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"), planned(M2, "Plan B"));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));
    await userEvent.click(button("Delete selected"));
    await expect.element(page.getByRole("dialog", { name: "Delete 2 missions?" })).toBeInTheDocument();
    fakeSocket.push("mission.updated", live(M2, "Plan B"));

    await userEvent.click(confirm());

    await expect
      .element(page.getByText(/Deleted 1 of 2 missions\. Could not delete 1: The mission is live\. Abort it first/))
      .toBeInTheDocument();
    expect(fakeDb.missions.requests.map((r) => r.id)).toEqual([M1]);
  });

  it("drops a selected mission from the selection when it goes live", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await userEvent.click(checkbox("Select Plan A"));
    await expect.element(page.getByText("1 selected")).toBeInTheDocument();

    fakeSocket.push("mission.updated", live(M1, "Plan A"));

    await expect.element(page.getByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
  });

  it("keeps the missions that failed selected after a bulk deletion, and deselects the ones that went", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"), planned(M2, "Plan B"));
    worker.use(missionEndpoints.failRemovalOf([M1], 403));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Delete selected"));
    await userEvent.click(confirm());

    await expect.element(page.getByText("Deleted 1 of 2 missions. Could not delete 1: Not allowed.")).toBeInTheDocument();
    await expect.element(page.getByText("1 selected")).toBeInTheDocument();
    await expect.element(checkbox("Select Plan A")).toBeChecked();
  });

  it("stops a bulk deletion at the first 429 and says how many were not attempted and how long to wait", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"), planned(M2, "Plan B"), planned(M3, "Plan C"));
    worker.use(missionEndpoints.rateLimitRemovalsAfter(1, 12));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Delete selected"));
    await userEvent.click(confirm());

    await expect
      .element(page.getByText("Deleted 1 of 3 missions. Stopped at the rate limit: 2 not attempted. Wait 12 s."))
      .toBeInTheDocument();
    expect(fakeDb.missions.requests).toHaveLength(2); // the one that went through and the one refused; the last was never sent
  });

  it("offers a viewer no launch, delete or selection, only Open on map", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));

    await render("viewer");

    await expect.element(cell("Roof delivery")).toBeInTheDocument();
    await userEvent.click(menu("Roof delivery"));
    await expect.element(item("Open on map")).toBeInTheDocument();
    await expect.element(item("Rename")).not.toBeInTheDocument();
    await expect.element(item(/^Delete/)).not.toBeInTheDocument();
    await expect.element(button("Launch Roof delivery")).not.toBeInTheDocument();
    await expect.element(checkbox("Select all rows on this page")).not.toBeInTheDocument();
  });

  it("lets a visitor launch and delete the missions of their own sandbox", async () => {
    fakeDb.missions.add(planned(M1, "Roof delivery"));

    await render("visitor");

    await expect.element(button("Launch Roof delivery")).toBeInTheDocument();
    await userEvent.click(menu("Roof delivery"));
    await expect.element(item(/^Delete/)).toBeInTheDocument();
  });

  it("adds a mission created elsewhere and updates one from live events", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await expect.element(cell("Plan A")).toBeInTheDocument();

    fakeSocket.push("mission.updated", planned(M2, "Plan B"));
    await expect.element(cell("Plan B")).toBeInTheDocument();
    fakeSocket.push("mission.updated", live(M1, "Plan A"));

    await expect.element(cell("Active")).toBeInTheDocument();
  });

  it("removes a mission from the table on mission.removed, and does not bring it back on a late update", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await expect.element(cell("Plan A")).toBeInTheDocument();

    fakeSocket.push("mission.removed", { id: M1, drone_id: "d1" });
    fakeSocket.push("mission.updated", planned(M1, "Plan A"));

    await expect.element(cell("Plan A")).not.toBeInTheDocument();
  });

  it("says when more missions exist and loads the next page on request", async () => {
    worker.use(missionEndpoints.pagedList([planned(M1, "Plan A")], [planned(M2, "Plan B")]));
    await render();
    await expect.element(page.getByText("Showing 1 of more")).toBeInTheDocument();
    await expect.element(page.getByText(/Search, sorting and counts cover only what is loaded/)).toBeInTheDocument();

    await userEvent.click(button("Load more"));

    await expect.element(cell("Plan B")).toBeInTheDocument();
    await expect.element(page.getByText(/Showing \d+ of more/)).not.toBeInTheDocument();
    expect(fakeDb.missions.listed.at(-1)?.get("cursor")).toBe("page-2");
  });

  it("moves the focus to the first new row's checkbox after Load more", async () => {
    worker.use(missionEndpoints.pagedList([planned(M1, "Plan A")], [planned(M2, "Plan B", { created_at: "2026-02-01T00:00:00Z" })]));
    await render();

    await userEvent.click(button("Load more"));

    await expect.element(checkbox("Select Plan B")).toHaveFocus();
  });

  it("shows no more-missions note when everything is loaded", async () => {
    fakeDb.missions.add(planned(M1, "Plan A"));

    await render();

    await expect.element(cell("Plan A")).toBeInTheDocument();
    await expect.element(page.getByText(/of more/)).not.toBeInTheDocument();
  });

  it("shows the time to the next stop and to the end of an active mission, and a dash otherwise", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1", state: liveStateFaketory.build() }));
    fakeDb.missions.add(live(M1, "Roof delivery", { waypoint_index: 0 }), planned(M2, "Plan A"));

    await render();

    await expect.element(cell("next about 2 min, end about 4 min")).toBeInTheDocument();
    await expect.element(page.getByRole("columnheader", { name: "Time left" })).toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations with a menu open and a locked row in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.missions.add(planned(M1, "Plan A"), live(M2, "Run B", { started_at: minutesAgo(3) }));
    await render();
    await expect.element(cell("Run B")).toBeInTheDocument();
    await userEvent.click(menu("Run B"));

    expect(await axeViolations()).toEqual([]);
  });

  it("keeps a row's menu inside a 390 px screen", async () => {
    await page.viewport(390, 1100);
    fakeDb.missions.add(planned(M1, "Plan A"));
    await render();
    await userEvent.click(menu("Plan A"));

    const box = page.getByRole("menu").element().getBoundingClientRect();

    expect(box.left).toBeGreaterThanOrEqual(0);
    expect(box.right).toBeLessThanOrEqual(390);
  });

  it("sorts the When column by one moment per mission: ended, else started, else created", async () => {
    fakeDb.missions.add(
      planned(M1, "Plan A", { created_at: "2026-01-03T00:00:00Z" }),
      finished(M2, "Done B", { created_at: "2026-01-01T00:00:00Z", started_at: "2026-01-01T01:00:00Z", ended_at: "2026-01-04T00:00:00Z" }),
      live(M3, "Run C", { created_at: "2026-01-01T00:00:00Z", started_at: "2026-01-02T00:00:00Z" }),
    );
    await render();
    await expect.element(cell("Run C")).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "When" }));

    const titles = page.getByRole("cell", { name: /^(Plan A|Done B|Run C)$/ }).elements().map((c) => c.textContent?.trim());
    expect(titles).toEqual(["Run C", "Plan A", "Done B"]);
  });
});
