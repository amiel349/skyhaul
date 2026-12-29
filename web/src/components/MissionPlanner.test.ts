import { droneFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useMissionsStore } from "../stores/missions";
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
  return { pinia, mapPick: useMapPickStore(pinia), missions: useMissionsStore(pinia) };
}

afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow
const button = (name: string) => page.getByRole("button", { name, exact: true });
const latitude = () => page.getByRole("textbox", { name: "Latitude" });
const longitude = () => page.getByRole("textbox", { name: "Longitude" });

async function typeWaypoint(): Promise<void> {
  await userEvent.click(button("Add waypoint"));
  await userEvent.fill(latitude(), "32.01");
  await userEvent.fill(longitude(), "34.81");
}

describe("MissionPlanner", () => {
  it("restores a failed plan for its original aircraft after switching during Save", async () => {
    const { pinia, missions } = await renderPlanner();
    fakeDb.drones.add(droneFaketory.build({ id: "d2", name: "Bravo" }));
    await useFleetStore(pinia).loadAll();
    const selection = useSelectionStore(pinia);
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    worker.use(missionEndpoints.respondWith("create", 503, { gate, detail: "Service unavailable" }));
    await typeWaypoint();
    await userEvent.click(button("Save plan"));
    await expect.poll(() => fakeDb.missions.requests.length).toBe(1);

    selection.select("d2");
    await expect.element(page.getByText("For Bravo")).toBeVisible();
    release();

    await expect.poll(() => missions.saveNotice?.droneId).toBe("d1");
    await expect.element(latitude()).not.toBeInTheDocument();
    selection.select("d1");
    await expect.element(latitude()).toHaveValue("32.01");
    await expect.element(longitude()).toHaveValue("34.81");
    expect(fakeDb.missions.requests).toHaveLength(1);
  });

  it("saves the waypoints clicked on the map as a plan that is not started", async () => {
    const { mapPick } = await renderPlanner();
    await userEvent.click(button("Add on map"));
    // What the map does with a click while routing (FleetMap's own test covers the click).
    mapPick.pick(32.01, 34.81);
    await expect.element(latitude()).toHaveValue("32.010000");
    mapPick.pick(32.02, 34.82);
    await expect.element(latitude()).toHaveValue("32.020000");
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

  it("sends the trimmed name, and no name when the field is blank", async () => {
    await renderPlanner();
    await typeWaypoint();
    await userEvent.fill(page.getByRole("textbox", { name: "Name (optional)" }), "  Harbour run ");
    await userEvent.click(button("Save plan"));
    await expect.poll(() => fakeDb.missions.requests).toHaveLength(1);

    await userEvent.fill(page.getByRole("textbox", { name: "Name (optional)" }), "   ");
    await userEvent.click(button("Save plan"));

    await expect.poll(() => fakeDb.missions.requests).toHaveLength(2);
    expect(fakeDb.missions.requests.map((r) => r.body)).toMatchObject([{ name: "Harbour run" }, { start: false }]);
    expect(fakeDb.missions.requests[1]?.body).not.toHaveProperty("name");
  });

  it("stops the name at 80 characters", async () => {
    await renderPlanner();

    await userEvent.fill(page.getByRole("textbox", { name: "Name (optional)" }), "x".repeat(100));

    await expect.element(page.getByRole("textbox", { name: "Name (optional)" })).toHaveValue("x".repeat(80));
  });

  it("shows the server's message for the name next to the field", async () => {
    worker.use(missionEndpoints.respondWith("create", 422, { fields: { name: ["Name is not allowed"] } }));
    await renderPlanner();
    await typeWaypoint();

    await userEvent.fill(page.getByRole("textbox", { name: "Name (optional)" }), "bad");
    await userEvent.click(button("Save plan"));

    await expect.element(page.getByText("Name is not allowed")).toBeInTheDocument();
    await expect.element(page.getByRole("textbox", { name: "Name (optional)" })).toBeInvalid();
  });

  it("describes what each save button does in a tooltip, not in a paragraph", async () => {
    await renderPlanner();
    await typeWaypoint();

    await expect.element(button("Save plan")).toHaveAccessibleDescription("Keeps it as Planned. Launch it later from the list.");
    await expect.element(button("Save and launch")).toHaveAccessibleDescription("Saves it and sends it to the drone now.");
    await expect.element(page.getByText("Keeps it as Planned. Launch it later from the list.")).not.toBeVisible();

    button("Save plan").element().focus();

    await expect.element(page.getByText("Keeps it as Planned. Launch it later from the list.")).toBeVisible();
    await userEvent.keyboard("{Escape}");
    await expect.element(page.getByText("Keeps it as Planned. Launch it later from the list.")).not.toBeVisible();
  });

  it("makes Save and launch the primary button and Save plan the secondary one", async () => {
    await renderPlanner();
    await typeWaypoint();

    const plan = getComputedStyle(button("Save plan").element());
    const launch = getComputedStyle(button("Save and launch").element());

    expect(plan.backgroundColor).toBe("rgba(0, 0, 0, 0)");
    expect(launch.backgroundColor).not.toBe("rgba(0, 0, 0, 0)");
  });

  it("lists the stops as compact numbered rows that are edited in place", async () => {
    await renderPlanner();
    await userEvent.click(button("Add waypoint"));
    await userEvent.click(button("Add waypoint"));
    await userEvent.click(page.getByRole("button", { name: /^Edit waypoint 1/i }));
    await userEvent.fill(latitude(), "32.0483");
    await userEvent.fill(longitude(), "34.7925");

    const first = page.getByRole("group", { name: "Waypoint 1" });
    await expect.element(first).toMatchTextContent("1");
    await expect.element(first.getByRole("textbox", { name: "Latitude" })).toHaveValue("32.0483");
    await expect.element(first.getByRole("textbox", { name: "Altitude (m)" })).toHaveValue("30");
    await expect.element(first).toMatchTextContent("Latitude (°)");
    const second = page.getByRole("group", { name: "Waypoint 2" });
    await expect.element(second.getByRole("textbox", { name: "Latitude" })).not.toBeInTheDocument();
    await userEvent.click(second.getByRole("button", { name: /^Edit waypoint 2/i }));
    await expect.element(first.getByRole("textbox", { name: "Latitude" })).not.toBeInTheDocument();
    await expect.element(first).toMatchTextContent("32.0483°, 34.7925° · 30 m");
  });

  it("removes a stop with its × button and numbers the rest again", async () => {
    await renderPlanner();
    await userEvent.click(button("Add waypoint"));
    await userEvent.click(button("Add waypoint"));
    await userEvent.fill(latitude(), "32.5");

    await userEvent.click(button("Remove waypoint 1"));

    await expect.element(page.getByRole("group", { name: "Waypoint 2" })).not.toBeInTheDocument();
    await expect.element(latitude()).toHaveValue("32.5");
  });

  describe("with no drone selected", () => {
    /** The planner with Alpha and Bravo in the fleet and none selected; `arriving` is a New mission link. */
    async function renderUnselected(drones = ["Alpha", "Bravo"], arriving = false) {
      drones.forEach((name, i) => fakeDb.drones.add(droneFaketory.build({ id: `d${i + 1}`, name })));
      const { pinia } = await renderComponent(MissionPlanner, { user: { role: "dispatcher" } });
      useSelectionStore(pinia).plannerFocus = arriving;
      await useFleetStore(pinia).loadAll();
      return useSelectionStore(pinia);
    }
    const picker = () => page.getByRole("combobox", { name: "Plan for" });

    it("offers the fleet's drones, and choosing one selects it and shows its form", async () => {
      const selection = await renderUnselected();

      await userEvent.selectOptions(picker(), "Bravo");

      await expect.element(page.getByText("For Bravo")).toBeVisible();
      expect(selection.selectedId).toBe("d2");
      expect(selection.centreRequest).toEqual({ id: "d2" });
      await expect.element(page.getByRole("heading", { name: "New mission" })).toHaveFocus();
    });

    it("chooses the only drone of the fleet for the dispatcher who arrives from New mission", async () => {
      const selection = await renderUnselected(["Alpha"], true);

      await expect.element(page.getByText("For Alpha")).toBeVisible();
      expect(selection.selectedId).toBe("d1");
    });

    it("says in one line that there is no drone to plan for", async () => {
      await renderUnselected([]);

      await expect.element(page.getByText("No drones in the fleet to plan for")).toBeVisible();
      await expect.element(picker()).not.toBeInTheDocument();
    });

    it("takes the keyboard on arrival from New mission", async () => {
      await renderUnselected(["Alpha", "Bravo"], true);

      await expect.element(picker()).toHaveFocus();
    });

    it("leaves the keyboard where it was when the Missions tab is opened by hand", async () => {
      await renderUnselected(["Alpha", "Bravo"], false);

      await expect.element(picker()).toBeVisible();
      expect(document.activeElement).toBe(document.body);
    });
  });

  it("puts the keyboard on its heading on arrival from New mission with a drone selected", async () => {
    const { pinia } = await renderPlanner();

    useSelectionStore(pinia).plannerFocus = true;

    await expect.element(page.getByRole("heading", { name: "New mission" })).toHaveFocus();
    await expect.element(page.getByText("For Alpha")).toBeVisible();
  });

  it("asks for a waypoint in one short line that is gone once a stop exists", async () => {
    await renderPlanner();
    await expect.element(page.getByTestId("mission-no-waypoints")).toBeVisible();
    await expect.element(page.getByText(/Keeps it as Planned/)).not.toBeVisible();

    await userEvent.click(button("Add waypoint"));

    await expect.element(page.getByTestId("mission-no-waypoints")).not.toBeInTheDocument();
  });

  it("puts the name field after the stops, just above the save buttons", async () => {
    await renderPlanner();
    await userEvent.click(button("Add waypoint"));

    const stops = page.getByRole("group", { name: "Waypoint 1" }).element();
    const name = page.getByRole("textbox", { name: "Name (optional)" }).element();

    expect(stops.compareDocumentPosition(name) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each(THEMES)("has no accessibility violations with stops and an error in the %s theme", async (theme) => {
    useTheme(theme);
    await renderPlanner();
    await typeWaypoint();
    await userEvent.fill(latitude(), "91");

    expect(await axeViolations()).toEqual([]);
  });

  it("fits a 390 px screen with three stops", async () => {
    await page.viewport(390, 1100);
    await renderPlanner();
    for (let i = 0; i < 3; i++) {
      await userEvent.click(button("Add waypoint"));
      await userEvent.fill(latitude(), "32.012345678912345");
      await userEvent.fill(longitude(), "34.012345678912345");
    }

    await expect.element(page.getByRole("group", { name: "Waypoint 3" })).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });

  it("asks before replacing a live mission and sends nothing until the dispatcher confirms", async () => {
    const { missions } = await renderPlanner();
    fakeDb.missions.add(missionFaketory.build({ id: "old", drone_id: "d1", state: "ACTIVE", name: "Harbour run" }));
    await missions.load();
    await typeWaypoint();

    await userEvent.click(button("Save and launch"));

    const dialog = page.getByRole("dialog", { name: "Replace the live mission?" });
    await expect.element(dialog).toMatchTextContent(
      "Alpha is flying Harbour run. Abort it with RETURN_HOME and launch the new plan when it lands?",
    );
    // The drone and the mission are in bold.
    expect(dialog.getByText("Alpha", { exact: true }).element().tagName).toBe("STRONG");
    expect(dialog.getByText("Harbour run", { exact: true }).element().tagName).toBe("STRONG");
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("saves the plan first, then aborts the live mission with RETURN_HOME", async () => {
    const { missions } = await renderPlanner();
    fakeDb.missions.add(missionFaketory.build({ id: "old", drone_id: "d1", state: "ACTIVE" }));
    await missions.load();
    await typeWaypoint();
    await userEvent.click(button("Save and launch"));

    await userEvent.click(button("Abort and replace"));

    await expect.poll(() => fakeDb.missions.requests.map((r) => r.action)).toEqual(["create", "abort"]);
    expect(fakeDb.missions.requests[0]?.body).toMatchObject({ start: false });
    expect(fakeDb.missions.requests[1]).toMatchObject({ id: "old", body: { action: "RETURN_HOME" } });
  });

  it("aborts only the confirmed mission: if it ends and another goes live while the question is open, it aborts nothing and says why", async () => {
    const { missions } = await renderPlanner();
    fakeDb.missions.add(missionFaketory.build({ id: "old", drone_id: "d1", state: "ACTIVE" }));
    await missions.load();
    await typeWaypoint();
    await userEvent.click(button("Save and launch"));
    await expect.element(page.getByRole("dialog", { name: "Replace the live mission?" })).toBeInTheDocument();
    missions.applyEvent(missionFaketory.build({ id: "old", drone_id: "d1", state: "COMPLETED" }));
    missions.applyUpdate(missionFaketory.build({ id: "other", drone_id: "d1", state: "ACTIVE", name: "Night patrol" }));

    await userEvent.click(button("Abort and replace"));

    await expect.poll(() => missions.openId).not.toBeNull();
    expect(fakeDb.missions.requests.map((r) => r.action)).toEqual(["create"]);
    expect(missions.actionError.get(missions.openId!)).toMatch(/^"Night patrol" went live on this drone meanwhile, so nothing was aborted/);
  });

  it("sends nothing when the replace question is cancelled", async () => {
    const { missions } = await renderPlanner();
    fakeDb.missions.add(missionFaketory.build({ id: "old", drone_id: "d1", state: "ACTIVE" }));
    await missions.load();
    await typeWaypoint();
    await userEvent.click(button("Save and launch"));

    await userEvent.click(button("Cancel"));

    await expect.element(page.getByRole("dialog", { name: "Replace the live mission?" })).not.toBeInTheDocument();
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("saves a plan without asking when the drone has a live mission, and leaves that mission alone", async () => {
    const { missions } = await renderPlanner();
    fakeDb.missions.add(missionFaketory.build({ id: "old", drone_id: "d1", state: "ACTIVE" }));
    await missions.load();
    await typeWaypoint();

    await userEvent.click(button("Save plan"));

    await expect.poll(() => fakeDb.missions.requests.map((r) => r.action)).toEqual(["create"]);
  });


  it("keeps Save disabled without a waypoint or with a coordinate out of range, and says why", async () => {
    await renderPlanner();
    await expect.element(page.getByTestId("mission-no-waypoints")).toBeInTheDocument();
    await expect.element(button("Save plan")).toBeDisabled();
    await expect.element(button("Save and launch")).toBeDisabled();
    await typeWaypoint();
    await expect.element(button("Save plan")).toBeEnabled();

    await userEvent.fill(latitude(), "91");

    await expect.element(latitude()).toHaveAccessibleDescription("Latitude: Must be -90 to 90");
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

    await expect.element(longitude()).toHaveAccessibleDescription("Longitude: Outside the service area.");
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
      expect.stringContaining("Battery below 15%"),
    );
    await expect.element(button("Save plan")).toBeEnabled();
  });
});
