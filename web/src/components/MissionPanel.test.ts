import { droneFaketory, missionFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { useFleetStore } from "../stores/fleet";
import { useMissionsStore } from "../stores/missions";
import { useSelectionStore } from "../stores/selection";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { missionEndpoints } from "../../tests/fake-endpoints";
import { worker } from "../../tests/worker";
import { renderComponent } from "../../tests/render";
import MissionPanel from "./MissionPanel.vue";

const button = (name: string) => page.getByRole("button", { name, exact: true });
const shown = (text: string) => page.getByText(text, { exact: true });

describe("MissionPanel", () => {
  it("opens a launched mission and follows it from DISPATCHING to ACTIVE", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    const { pinia } = await renderComponent(MissionPanel, { user: { role: "visitor" }, realtime: true });
    await useFleetStore(pinia).loadAll();
    useSelectionStore(pinia).select("d1");
    await userEvent.click(button("Add waypoint"));
    await userEvent.fill(page.getByRole("textbox", { name: "Latitude" }), "32.01");
    await userEvent.fill(page.getByRole("textbox", { name: "Longitude" }), "34.81");

    await userEvent.click(button("Save and launch"));

    const panel = page.getByRole("region", { name: "Missions", exact: true });
    await expect.element(panel.getByRole("heading", { name: "Alpha · 1 stop" })).toBeVisible();
    await expect.element(panel.getByRole("heading", { name: "Missions", exact: true })).not.toBeInTheDocument();
    await expect.element(shown("Dispatching")).toBeInTheDocument();
    const [mission] = [...fakeDb.missions.missions.values()];
    fakeSocket.push("mission.updated", fakeDb.missions.move(mission?.id ?? "", "ACTIVE"));
    await expect.element(shown("Active")).toBeInTheDocument();

    await userEvent.click(button("Dismiss details"));
    await expect.element(panel.getByRole("heading", { name: "Missions", exact: true })).toBeVisible();
    await expect.element(page.getByRole("button", { name: /Active.*Alpha/ })).toBeInTheDocument();
  });

  it("opens a saved plan as Planned, and renames it there", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    const { pinia } = await renderComponent(MissionPanel, { user: { role: "dispatcher" } });
    await useFleetStore(pinia).loadAll();
    useSelectionStore(pinia).select("d1");
    await userEvent.click(button("Add waypoint"));
    await userEvent.fill(page.getByRole("textbox", { name: "Latitude" }), "32.01");
    await userEvent.fill(page.getByRole("textbox", { name: "Longitude" }), "34.81");

    await userEvent.click(button("Save plan"));

    await expect.element(page.getByRole("heading", { name: "Alpha · 1 stop" })).toBeVisible();
    await expect.element(shown("Planned")).toBeInTheDocument();
    await userEvent.click(button("Rename"));
    await userEvent.fill(page.getByRole("textbox", { name: "Mission name" }), "Harbour run");
    await userEvent.click(button("Save name"));
    await expect.element(page.getByRole("heading", { name: "Harbour run" })).toBeVisible();
    expect([...fakeDb.missions.missions.values()]).toMatchObject([{ state: "PLANNED", name: "Harbour run" }]);
  });

  it("ignores an old save after switching away and back to the same aircraft", async () => {
    let release = () => {};
    worker.use(missionEndpoints.holdBack("create", new Promise<void>((resolve) => (release = resolve))));
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }), droneFaketory.build({ id: "d2", name: "Bravo" }));
    const { pinia } = await renderComponent(MissionPanel, { user: { role: "dispatcher" } });
    await useFleetStore(pinia).loadAll();
    const selection = useSelectionStore(pinia);
    selection.select("d1");
    await userEvent.click(button("Add waypoint"));
    await userEvent.fill(page.getByRole("textbox", { name: "Latitude" }), "32.01");
    await userEvent.fill(page.getByRole("textbox", { name: "Longitude" }), "34.81");
    await userEvent.fill(page.getByRole("textbox", { name: "Name (optional)" }), "First plan");
    await userEvent.click(button("Save plan"));
    await expect.poll(() => fakeDb.missions.requests.length).toBe(1);

    selection.select("d2");
    await expect.element(shown("For Bravo")).toBeInTheDocument();
    await expect.element(page.getByRole("textbox", { name: "Name (optional)" })).toHaveValue("");
    selection.select("d1");
    await expect.element(shown("For Alpha")).toBeInTheDocument();
    release();

    await expect.element(page.getByRole("button", { name: /First plan.*Planned/ })).toBeInTheDocument();
    await expect.element(shown("For Alpha")).toBeInTheDocument();
  });

  it("moves the focus to the list heading after a mission is deleted", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    const { pinia } = await renderComponent(MissionPanel, { user: { role: "dispatcher" } });
    useMissionsStore(pinia).open("m1");
    await userEvent.click(button("More actions for this mission"));
    await userEvent.click(page.getByRole("menuitem", { name: "Delete mission" }));

    await userEvent.click(button("Delete"));

    await expect.element(page.getByRole("heading", { name: "All missions" })).toHaveFocus();
  });


  it("shows a viewer the list without the planner", async () => {
    await renderComponent(MissionPanel, { user: { role: "viewer" } });

    await expect.element(page.getByRole("heading", { name: "All missions" })).toBeInTheDocument();
    await expect.element(page.getByRole("heading", { name: "New mission" })).not.toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations for the planner and the list in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    const { pinia } = await renderComponent(MissionPanel, { user: { role: "dispatcher" } });
    await useFleetStore(pinia).loadAll();
    useSelectionStore(pinia).select("d1");
    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });
});
