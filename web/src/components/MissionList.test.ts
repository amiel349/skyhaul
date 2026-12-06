import { droneFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMissionsStore } from "../stores/missions";
import { fakeDb } from "../../tests/fake-db";
import { renderComponent } from "../../tests/render";
import MissionList from "./MissionList.vue";

const row = (name: RegExp) => page.getByRole("button", { name });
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
    await expect.element(row(/PLANNED.*Alpha/)).toBeInTheDocument();

    await userEvent.selectOptions(page.getByRole("combobox", { name: "State" }), "FAILED");

    await expect.element(row(/Alpha/)).not.toBeInTheDocument();
    await expect.element(row(/FAILED.*Bravo/)).toBeInTheDocument();
    await expect.poll(query).toEqual({ state: "FAILED", limit: "200" });

    await userEvent.selectOptions(page.getByRole("combobox", { name: "Drone" }), "d1");

    await expect.element(page.getByText("No missions")).toBeInTheDocument();
    await expect.poll(query).toEqual({ state: "FAILED", drone_id: "d1", limit: "200" });
  });


  it("shows the mission's name, or a title from its last waypoint when it has none", async () => {
    fakeDb.missions.add(
      missionFaketory.build({ id: "m1", name: "Harbour run" }),
      missionFaketory.build({ id: "m2", name: null, created_at: "2025-01-01T00:00:00Z" }),
    );

    await renderComponent(MissionList, { user: { role: "viewer" } });

    await expect.element(row(/Harbour run/)).toBeInTheDocument();
    await expect.element(row(/Mission to 32.02000, 34.80000/)).toBeInTheDocument();
  });

  it("launches a planned mission from its row", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", name: "Harbour run" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });

    await userEvent.click(page.getByRole("button", { name: "Launch Harbour run" }));

    await expect.element(row(/DISPATCHING/)).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).not.toBeInTheDocument();
    expect(fakeDb.missions.requests).toMatchObject([{ action: "start", id: "m1" }]);
  });

  it("offers Launch only on planned missions, and not to a viewer", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1", state: "ACTIVE" }));
    await renderComponent(MissionList, { user: { role: "dispatcher" } });
    await expect.element(row(/ACTIVE/)).toBeInTheDocument();

    await expect.element(page.getByRole("button", { name: /Launch/ })).not.toBeInTheDocument();
  });

  it("hides Launch from a viewer", async () => {
    fakeDb.missions.add(missionFaketory.build({ id: "m1" }));
    await renderComponent(MissionList, { user: { role: "viewer" } });
    await expect.element(row(/PLANNED/)).toBeInTheDocument();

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

    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).toBeDisabled();
    await expect.element(page.getByRole("button", { name: "Launch Harbour run" })).toHaveAccessibleDescription(
      "Launch is unavailable: Battery below 15%.",
    );
  });


  it("opens the mission that is picked", async () => {
    fakeDb.missions.add(missionFaketory.build());
    const { pinia } = await renderComponent(MissionList, { user: { role: "viewer" } });

    await userEvent.click(row(/PLANNED.*d1/));

    expect(useMissionsStore(pinia).openId).toBe(missionFaketory.build().id);
  });
});
