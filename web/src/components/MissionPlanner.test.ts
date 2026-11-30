import { droneFaketory, liveStateFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useSelectionStore } from "../stores/selection";
import { fakeDb } from "../../tests/fake-db";
import { missionEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import MissionPlanner from "./MissionPlanner.vue";

/** The planner with the drone "Alpha" selected. */
async function renderPlanner(state = liveStateFaketory.build()) {
  fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha", state }));
  const { pinia } = await renderComponent(MissionPlanner, { user: { role: "dispatcher" } });
  await useFleetStore(pinia).loadAll();
  useSelectionStore(pinia).select("d1");
  useConnectionStore(pinia).set("live");
  await expect.element(page.getByText("For Alpha")).toBeInTheDocument();
  return { pinia, mapPick: useMapPickStore(pinia) };
}

const button = (name: string) => page.getByRole("button", { name, exact: true });
const latitude = () => page.getByRole("textbox", { name: "Latitude" });
const longitude = () => page.getByRole("textbox", { name: "Longitude" });

async function typeWaypoint(): Promise<void> {
  await userEvent.click(button("Add waypoint"));
  await userEvent.fill(latitude(), "32.01");
  await userEvent.fill(longitude(), "34.81");
}

describe("MissionPlanner", () => {
  it("saves the waypoints clicked on the map as a plan that is not started", async () => {
    const { mapPick } = await renderPlanner();
    await userEvent.click(button("Add on map"));
    // What the map does with a click while routing (FleetMap's own test covers the click).
    mapPick.pick(32.01, 34.81);
    await expect.element(latitude()).toHaveValue("32.010000");
    mapPick.pick(32.02, 34.82);
    await expect.element(latitude().nth(1)).toHaveValue("32.020000");
    expect(mapPick.route?.points).toHaveLength(2);

    await userEvent.click(button("Save plan"));

    await expect.poll(() => fakeDb.missions.requests.map((r) => r.body)).toEqual([
      {
        drone_id: "d1",
        waypoints: [
          { lat: 32.01, lon: 34.81, altitude_m: 30 },
          { lat: 32.02, lon: 34.82, altitude_m: 30 },
        ],
        start: false,
      },
    ]);
    expect(mapPick.routing).toBe(false);
  });

  it("sends start true for Save and launch, once for a double click", async () => {
    let open = (): void => {};
    worker.use(missionEndpoints.holdBack("create", new Promise<void>((resolve) => (open = resolve))));
    await renderPlanner();
    await typeWaypoint();

    await userEvent.dblClick(button("Save and launch"));

    await expect.element(button("Save and launch")).toBeDisabled();
    await expect.element(button("Save plan")).toBeDisabled();
    await expect.poll(() => fakeDb.missions.requests).toHaveLength(1);
    expect(fakeDb.missions.requests[0]?.body).toMatchObject({ drone_id: "d1", start: true });
    expect(fakeDb.missions.requests[0]?.idempotencyKey).toBeTruthy();
    open();
    await expect.element(button("Save and launch")).toBeEnabled();
  });

  it("keeps Save disabled without a waypoint or with a coordinate out of range, and says why", async () => {
    await renderPlanner();
    await expect.element(page.getByText("Add at least one waypoint")).toBeInTheDocument();
    await expect.element(button("Save plan")).toBeDisabled();
    await expect.element(button("Save and launch")).toBeDisabled();
    await typeWaypoint();
    await expect.element(button("Save plan")).toBeEnabled();

    await userEvent.fill(latitude(), "91");

    await expect.element(latitude()).toHaveAccessibleDescription("Must be -90 to 90");
    await expect.element(latitude()).toHaveAttribute("aria-invalid", "true");
    await expect.element(button("Save plan")).toBeDisabled();
    await expect.element(button("Save and launch")).toBeDisabled();
  });

  it("shows the field messages of a 422 next to their inputs", async () => {
    worker.use(
      missionEndpoints.respondWith("create", 422, {
        detail: "The request failed validation.",
        fields: { "waypoints.0.lon": ["Outside the service area."], drone_id: ["Unknown."] },
      }),
    );
    await renderPlanner();
    await typeWaypoint();

    await userEvent.click(button("Save plan"));

    await expect.element(longitude()).toHaveAccessibleDescription("Outside the service area.");
    await expect.element(page.getByRole("alert")).toMatchTextContent("The request failed validation.");
    await expect.element(page.getByRole("alert")).toMatchTextContent("drone_id: Unknown.");
    await expect.element(latitude()).toHaveValue("32.01");
  });

  it.each([
    [409, "The drone already has a live mission.", "The drone already has a live mission."],
    [403, "Missing permission", "Not allowed"],
  ])("says why a %i save failed and keeps the draft", async (status, detail, shown) => {
    worker.use(missionEndpoints.respondWith("create", status, { detail }));
    await renderPlanner();
    await typeWaypoint();

    await userEvent.click(button("Save and launch"));

    await expect.element(page.getByRole("alert")).toHaveTextContent(shown);
    await expect.element(latitude()).toHaveValue("32.01");
    // A conflict means our picture is old: the list is read again.
    expect(fakeDb.missions.listed).toHaveLength(status === 409 ? 1 : 0);
  });

  it("disables only Save and launch for a drone whose battery cannot start a mission", async () => {
    await renderPlanner(liveStateFaketory.build({ flight_state: "LANDED", battery_pct: 12 }));

    await typeWaypoint();

    await expect.element(button("Save and launch")).toBeDisabled();
    await expect.element(button("Save and launch")).toHaveAccessibleDescription(
      "Launch is unavailable: Battery below 15%.",
    );
    await expect.element(button("Save plan")).toBeEnabled();
  });
});
