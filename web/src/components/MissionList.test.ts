import { droneFaketory, missionFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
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
    await expect.element(row(/Alpha.*PLANNED/)).toBeInTheDocument();

    await userEvent.selectOptions(page.getByRole("combobox", { name: "State" }), "FAILED");

    await expect.element(row(/Alpha/)).not.toBeInTheDocument();
    await expect.element(row(/Bravo.*FAILED/)).toBeInTheDocument();
    await expect.poll(query).toEqual({ state: "FAILED", limit: "200" });

    await userEvent.selectOptions(page.getByRole("combobox", { name: "Drone" }), "d1");

    await expect.element(page.getByText("No missions")).toBeInTheDocument();
    await expect.poll(query).toEqual({ state: "FAILED", drone_id: "d1", limit: "200" });
  });

  it("opens the mission that is picked", async () => {
    fakeDb.missions.add(missionFaketory.build());
    const { pinia } = await renderComponent(MissionList, { user: { role: "viewer" } });

    await userEvent.click(row(/d1.*PLANNED/));

    expect(useMissionsStore(pinia).openId).toBe(missionFaketory.build().id);
  });
});
