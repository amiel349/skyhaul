import { droneFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMissionsStore } from "../stores/missions";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { missionEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import MissionList from "./MissionList.vue";

// The open button of a row, not its Launch or ⋯ button (their names carry the title too).
const row = (name: RegExp) => page.getByRole("button", { name: new RegExp(`^(?!Launch |More actions )(?=.*(?:${name.source}))`) });
const menu = (title: string) => page.getByRole("button", { name: `More actions for ${title}` });
const item = (name: string | RegExp) => page.getByRole("menuitem", { name });
/** A time this many minutes before now, so the relative text is stable. */
const minutesAgo = (minutes: number): string => new Date(Date.now() - minutes * 60_000).toISOString();
/** Open a row's ⋯ menu and pick an action. */
async function choose(title: string, action: RegExp | string): Promise<void> {
  await userEvent.click(menu(title));
  await userEvent.click(item(action));
}
afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow
const query = () => Object.fromEntries(fakeDb.missions.listed.at(-1) ?? []);

describe("MissionList", () => {
  it("asks the server for the chosen state and drone and shows the result", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }), droneFaketory.build({ id: "d2", name: "Bravo" }));
    fakeDb.missions.add(
      missionFaketory.build({ id: "m1", drone_id: "d1", state: "PLANNED" }),
      missionFaketory.build({ id: "m2", drone_id: "d2", state: "FAILED" }),
    );
    const { pinia } = await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await useFleetStore(pinia).loadAll();
    await expect.element(row(/Planned.*Alpha/)).toBeInTheDocument();

    await userEvent.selectOptions(page.getByRole("combobox", { name: "State" }), "FAILED");

    await expect.element(row(/Alpha/)).not.toBeInTheDocument();
    await expect.element(row(/Failed.*Bravo/)).toBeInTheDocument();
    await expect.poll(query).toEqual({ state: "FAILED", limit: "200" });

    await userEvent.selectOptions(page.getByRole("combobox", { name: "Drone" }), "d1");

    await expect.element(page.getByText("No missions")).toBeInTheDocument();
    await expect.poll(query).toEqual({ state: "FAILED", drone_id: "d1", limit: "200" });
  });


  it("shows the mission's name, or the drone and the number of stops when it has none", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Sandbox drone 5" }));
    fakeDb.missions.add(
      missionFaketory.build({ id: "m1", name: "Harbour run" }),
      missionFaketory.build({ id: "m2", name: null, waypoints: missionFaketory.waypoints(12), created_at: "2025-01-01T00:00:00Z" }),
    );
    const { pinia } = await renderComponent(MissionList, { user: { role: "viewer" } });
    await useFleetStore(pinia).loadAll();

    await expect.element(row(/Harbour run/)).toBeInTheDocument();
    await expect.element(row(/Sandbox drone 5 · 12 stops/)).toBeInTheDocument();
    await expect.element(row(/Mission to/)).not.toBeInTheDocument();
  });

  it("shows when the mission was created, started or ended as a relative time with the exact one in a tooltip", async () => {
    fakeDb.missions.add(
      missionFaketory.build({ id: "m1", name: "Plan", state: "PLANNED", created_at: minutesAgo(30) }),
      missionFaketory.build({ id: "m2", name: "Run", state: "ACTIVE", started_at: minutesAgo(3) }),
      missionFaketory.build({ id: "m3", name: "Done", state: "COMPLETED", ended_at: "2026-03-04T05:06:07Z" }),
    );
    await renderComponent(MissionList, { user: { role: "viewer" } });

    await expect.element(row(/Plan.*Created 30 min ago/)).toBeInTheDocument();
    await expect.element(row(/Run.*Started 3 min ago/)).toBeInTheDocument();
    await expect.element(row(/Done.*Ended/)).toBeInTheDocument();
    await userEvent.hover(row(/Done/).getByRole("time"));
    await expect.element(page.getByRole("tooltip")).toMatchTextContent(/2026-03-04 05:06:07 UTC · local/);
  });

  it("launches a planned mission from its row", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });

    await userEvent.click(page.getByRole("button", { name: "Launch Harbour run" }));

    await expect.element(row(/Dispatching/)).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).not.toBeInTheDocument();
    expect(fakeDb.missions.requests).toMatchObject([{ action: "start", id: "m1" }]);
  });

  it("offers Launch only on planned missions, and not to a viewer", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", state: "ACTIVE" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await expect.element(row(/Active/)).toBeInTheDocument();

    await expect.element(page.getByRole("button", { name: /Launch/ })).not.toBeInTheDocument();
  });

  it("hides Launch from a viewer", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1" }));
    await renderComponent(MissionList, { user: { role: "viewer" } });
    await expect.element(row(/Planned/)).toBeInTheDocument();

    await expect.element(page.getByRole("button", { name: /Launch/ })).not.toBeInTheDocument();
  });

  it("disables Launch with the reason when the drone's battery is too low", async () => {
    fakeDb.drones.add(
      droneFaketory.build({ id: "d1", name: "Alpha", state: liveStateFaketory.build({ flight_state: "LANDED", battery_pct: 12 }) }),
    );
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    const { pinia } = await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await useFleetStore(pinia).loadAll();
    useConnectionStore(pinia).set("live");

    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).toHaveAttribute("aria-disabled", "true");
    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).toHaveAccessibleDescription(
      "Launch is unavailable: Battery below 15%.",
    );
    await userEvent.click(page.getByRole("button", { name: "Launch Harbour run" }), { force: true });
    expect(fakeDb.missions.requests).toEqual([]);
  });


  const confirmDelete = () => page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true });

  it("deletes a mission from its row after the confirmation and moves the focus to the heading", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    const { pinia } = await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await choose("Harbour run", /^Delete/);
    await expect.element(page.getByRole("dialog")).toMatchTextContent(
      '"Harbour run" has not been launched. It is removed for everyone and its history is hidden.',
    );
    expect(fakeDb.missions.requests).toEqual([]);

    await userEvent.click(confirmDelete());

    await expect.poll(() => useMissionsStore(pinia).byId.has("m1")).toBe(false);
    expect(fakeDb.missions.requests).toMatchObject([{ action: "remove", id: "m1" }]);
    await expect.element(page.getByRole("heading", { name: "All missions" })).toHaveFocus();
  });

  it("does not delete when the confirmation is cancelled", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await choose("Harbour run", /^Delete/);

    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Cancel" }));

    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    await expect.element(menu("Harbour run")).toHaveFocus();
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("says a finished mission is finished in the confirmation", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run", state: "FAILED" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });

    await choose("Harbour run", /^Delete/);

    await expect.element(page.getByRole("dialog")).toMatchTextContent('"Harbour run" is finished.');
  });

  it("says deleting a plan that waits for a drone to land also cancels the launch", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Old run", state: "ACTIVE" }));
    const { pinia } = await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await useFleetStore(pinia).loadAll();
    const saved = await useMissionsStore(pinia).replaceLive("d1", "m1", missionFaketory.waypoints(1), "New run");
    if (!saved?.ok) throw new Error("the plan was not saved");

    await choose("New run", /^Delete/);

    await expect.element(page.getByRole("dialog")).toMatchTextContent(
      "Deleting it also cancels the launch that waits for Alpha to land.",
    );
  });

  it("treats a 404 on delete as already gone", async () => {
    worker.use(missionEndpoints.respondWith("remove", 404));
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    const { pinia } = await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await choose("Harbour run", /^Delete/);

    await userEvent.click(confirmDelete());

    await expect.poll(() => useMissionsStore(pinia).byId.has("m1")).toBe(false);
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps the row and says why when the delete is refused with 403", async () => {
    worker.use(missionEndpoints.respondWith("remove", 403));
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await choose("Harbour run", /^Delete/);

    await userEvent.click(confirmDelete());

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    await expect.element(row(/Harbour run/)).toBeInTheDocument();
  });

  it("keeps the abort-first sentence out of the rows and puts it inside the disabled Delete of the menu", async () => {
    fakeDb.missions.add(
      missionFaketory.build({ id: "m1", name: "Harbour run", state: "ACTIVE" }),
      missionFaketory.build({ id: "m2", name: "Night run", state: "DISPATCHING" }),
    );
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await expect.element(row(/Harbour run/)).toBeInTheDocument();
    await expect.element(page.getByText(/Abort the mission before deleting it/)).not.toBeInTheDocument();

    await userEvent.click(menu("Harbour run"));

    await expect.element(item(/^Delete/)).toHaveAttribute("aria-disabled", "true");
    await expect.element(item(/^Delete/)).toMatchTextContent("Abort the mission before deleting it");
  });

  it("keeps a disabled Delete reachable by keyboard and opens no dialog when it is pressed", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run", state: "ACTIVE" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await expect.element(menu("Harbour run")).toBeInTheDocument();
    menu("Harbour run").element().focus();

    await userEvent.keyboard("{ArrowUp}");
    await expect.element(item(/^Delete/)).toHaveFocus();
    await userEvent.keyboard("{Enter}");

    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("disables the confirm button when the mission went live while the dialog was open", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" }, realtime: true });
    await choose("Harbour run", /^Delete/);

    fakeSocket.push("mission.updated", missionFaketory.build({ id: "m1", name: "Harbour run", state: "ACTIVE" }));

    await expect.element(page.getByRole("dialog")).toMatchTextContent("is live. Abort it first.");
    await expect.element(confirmDelete()).toBeDisabled();
  });

  it("says to abort it first when the server answers 409 for a mission the page still showed as planned", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await choose("Harbour run", /^Delete/);
    fakeDb.missions.move("m1", "ACTIVE");

    await userEvent.click(confirmDelete());

    await expect.element(page.getByRole("alert")).toHaveTextContent("The mission is live. Abort it first");
    await userEvent.click(menu("Harbour run"));
    await expect.element(item(/^Delete/)).toHaveAttribute("aria-disabled", "true");
  });

  it("closes the dialog and says so when someone else removed the mission meanwhile", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" }, realtime: true });
    await choose("Harbour run", /^Delete/);

    fakeSocket.push("mission.removed", { id: "m1", drone_id: missionFaketory.build().drone_id });

    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    await expect.element(page.getByText("This mission was already removed")).toBeInTheDocument();
  });

  it("moves the focus to the heading when someone else removed the mission meanwhile", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" }, realtime: true });
    await choose("Harbour run", /^Delete/);

    fakeSocket.push("mission.removed", { id: "m1", drone_id: missionFaketory.build().drone_id });

    await expect.element(page.getByRole("heading", { name: "All missions" })).toHaveFocus();
  });

  it("sends one request when the confirm button is pressed twice", async () => {
    let release = (): void => {};
    worker.use(missionEndpoints.holdBack("remove", new Promise<void>((resolve) => (release = resolve))));
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await choose("Harbour run", /^Delete/);

    await userEvent.dblClick(confirmDelete());
    release();

    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    expect(fakeDb.missions.requests.filter(({ action }) => action === "remove")).toHaveLength(1);
  });

  it("disables Launch on a row while its delete is in flight", async () => {
    let release = (): void => {};
    worker.use(missionEndpoints.holdBack("remove", new Promise<void>((resolve) => (release = resolve))));
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await choose("Harbour run", /^Delete/);

    await userEvent.click(confirmDelete());

    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).toBeDisabled();
    release();
  });

  it("shows a viewer only Open on map in the menu, no Delete even on a live mission", async () => {
    fakeDb.missions.add(
      missionFaketory.build({ id: "m1", name: "Harbour run", state: "ACTIVE" }),
      missionFaketory.build({ id: "m2", name: "Night run", state: "PLANNED" }),
    );
    await renderComponent(MissionList, { user: { role: "viewer" } });
    await expect.element(row(/Night run/)).toBeInTheDocument();

    await userEvent.click(menu("Harbour run"));

    await expect.element(item("Open on map")).toBeInTheDocument();
    await expect.element(item("Rename")).not.toBeInTheDocument();
    await expect.element(item(/^Delete/)).not.toBeInTheDocument();
    await expect.element(page.getByText(/Abort the mission before deleting it/)).not.toBeInTheDocument();
  });

  it("gives the focus back to the menu button when the delete fails", async () => {
    worker.use(missionEndpoints.respondWith("remove", 403));
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await choose("Harbour run", /^Delete/);

    await userEvent.click(confirmDelete());

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    await expect.element(menu("Harbour run")).toHaveFocus();
  });

  it("opens the mission that is picked", async () => {
    fakeDb.missions.add(missionFaketory.build());
    const { pinia } = await renderComponent(MissionList, { user: { role: "viewer" } });

    await userEvent.click(row(/Planned.*d1/));

    expect(useMissionsStore(pinia).openId).toBe(missionFaketory.build().id);
  });

  it("opens the mission from Open on map in the menu", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    const { pinia } = await renderComponent(MissionList, { user: { role: "viewer" } });

    await choose("Harbour run", "Open on map");

    expect(useMissionsStore(pinia).openId).toBe("m1");
  });

  it("walks the menu with the keyboard and closes it with Escape", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await expect.element(menu("Harbour run")).toBeInTheDocument();
    menu("Harbour run").element().focus();

    await userEvent.keyboard("{ArrowDown}");
    await expect.element(item("Open on map")).toHaveFocus();
    await userEvent.keyboard("{ArrowDown}");
    await expect.element(item("Rename")).toHaveFocus();
    await userEvent.keyboard("{Escape}");

    await expect.element(item("Rename")).not.toBeInTheDocument();
    await expect.element(menu("Harbour run")).toHaveFocus();
  });

  it("renames a mission from the menu with the name field focused, and updates the row", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });

    await choose("Harbour run", "Rename");
    await expect.element(page.getByRole("textbox", { name: "Mission name" })).toHaveFocus();
    await expect.element(page.getByRole("textbox", { name: "Mission name" })).toHaveValue("Harbour run");
    await userEvent.fill(page.getByRole("textbox", { name: "Mission name" }), "Pier run");
    await userEvent.click(page.getByRole("button", { name: "Save name" }));

    await expect.element(row(/Pier run/)).toBeInTheDocument();
    expect(fakeDb.missions.requests).toMatchObject([{ action: "rename", id: "m1", body: { name: "Pier run" } }]);
  });

  it("offers Rename and Delete in the menu of a dispatcher's planned row, next to a visible Launch", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });

    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).toBeVisible();
    await userEvent.click(menu("Harbour run"));

    await expect.element(item("Open on map")).toBeVisible();
    await expect.element(item("Rename")).toBeVisible();
    await expect.element(item(/^Delete/)).toBeVisible();
  });

  it.each(THEMES)("has no accessibility violations with a menu open in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.missions.add(
      missionFaketory.build({ id: "m1", name: "Harbour run", state: "ACTIVE", started_at: minutesAgo(3), progress_pct: 40 }),
      missionFaketory.build({ id: "m2", name: "Night run", state: "PLANNED" }),
    );
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await userEvent.click(menu("Harbour run"));

    expect(await axeViolations()).toEqual([]);
  });

  it("keeps active and completed chips aligned with long titles and distinct symbols", async () => {
    await page.viewport(390, 1100);
    fakeDb.missions.add(
      missionFaketory.build({ id: "m1", name: "North freight delivery to the distribution hub near the harbour".repeat(2), state: "ACTIVE" }),
      missionFaketory.build({ id: "m2", name: "Roof delivery", state: "COMPLETED" }),
    );
    await renderComponent(MissionList, { user: { role: "dispatcher" } });

    const active = row(/North freight delivery/).getByText("Active", { exact: true });
    const completed = row(/Roof delivery/).getByText("Completed", { exact: true });
    await expect.element(active).toHaveAttribute("data-tone", "accent");
    await expect.element(completed).toHaveAttribute("data-tone", "ok");
    expect(completed.element().querySelector('[data-icon="check"]')).not.toBeNull();
    expect(active.element().getBoundingClientRect().right).toBeCloseTo(completed.element().getBoundingClientRect().right, 1);
  });

  it("does not overflow a 390 px screen with a long title", async () => {
    await page.viewport(390, 1100);
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "A".repeat(60) + " harbour run to the far north pier", state: "PLANNED" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await expect.element(page.getByRole("button", { name: "Launch " + "A".repeat(60) + " harbour run to the far north pier" })).toBeVisible();

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });
});
