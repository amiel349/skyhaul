import { droneFaketory, droneStateEventFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import type { Mission, User } from "../api/types";
import { humanize } from "./format";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useMissionsStore } from "../stores/missions";
import { fakeDb } from "../../tests/fake-db";
import { missionEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import MissionDetail from "./MissionDetail.vue";

/** The page of one mission of the drone "Alpha". */
async function renderDetail(over: Partial<Mission> = {}, role: User["role"] = "dispatcher") {
  const mission = missionFaketory.build(over);
  fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
  fakeDb.missions.add(mission);
  const { pinia } = await renderComponent(MissionDetail, { user: { role } });
  await useFleetStore(pinia).loadAll();
  const missions = useMissionsStore(pinia);
  missions.open(mission.id);
  await expect.element(page.getByText("Alpha", { exact: true })).toBeInTheDocument();
  await expect.element(page.getByText("State", { exact: true })).toBeInTheDocument();
  return { pinia, missions, id: mission.id };
}

const button = (name: string) => page.getByRole("button", { name, exact: true });
// A fact's value is the <dd> after its <dt>: terms and definitions pair up by position.
async function fact(label: string) {
  await expect.element(page.getByText(label, { exact: true })).toBeInTheDocument();
  const labels = page.getByRole("term").elements().map((term) => term.textContent?.trim());
  return page.getByRole("definition").nth(labels.indexOf(label));
}
const writes = () => fakeDb.missions.requests.map(({ action, id, body }) => ({ action, id, body }));

describe("MissionDetail", () => {
  it("launches a planned mission and disables the button until the answer returns", async () => {
    let open = (): void => {};
    worker.use(missionEndpoints.holdBack("start", new Promise<void>((resolve) => (open = resolve))));
    const { id } = await renderDetail();

    await userEvent.click(button("Launch"));

    await expect.element(button("Launch")).toBeDisabled();
    await expect.element(button("Cancel mission")).toBeDisabled();
    await expect.element(await fact("State")).toHaveTextContent("Planned");
    await expect.poll(writes).toHaveLength(1);
    open();
    await expect.element(await fact("State")).toHaveTextContent("Dispatching");
    expect(writes()).toEqual([{ action: "start", id, body: null }]);
  });

  it("cancels a planned mission", async () => {
    const { id } = await renderDetail();

    await userEvent.click(button("Cancel mission"));

    await expect.element(await fact("State")).toHaveTextContent("Cancelled");
    await expect.element(button("Launch")).not.toBeInTheDocument();
    expect(writes()).toEqual([{ action: "cancel", id, body: null }]);
  });

  it.each([
    ["Return home", "RETURN_HOME"],
    ["Land", "LAND"],
  ])("asks to confirm, then aborts an active mission with %s", async (choice, action) => {
    const { id } = await renderDetail({ state: "ACTIVE" });
    await userEvent.click(button("Abort"));
    await userEvent.click(button(choice));
    await expect.element(page.getByRole("dialog", { name: "Abort the mission?" })).toBeInTheDocument();
    expect(writes()).toEqual([]);

    await userEvent.click(button("Abort mission"));

    await expect.element(page.getByText("Abort sent. Waiting for the drone.")).toBeInTheDocument();
    await expect.element(await fact("State")).toHaveTextContent("Active");
    expect(writes()).toEqual([{ action: "abort", id, body: { action } }]);
  });

  it("shows the progress, the waypoint and the route as mission.updated arrives", async () => {
    const waypoints = missionFaketory.waypoints(5);
    const { pinia, missions, id } = await renderDetail({ state: "ACTIVE", waypoints });

    missions.applyEvent(fakeDb.missions.move(id, "ACTIVE", { progress_pct: 20, waypoint_index: 1 }));

    await expect.element(await fact("Progress")).toHaveTextContent("20%");
    await expect.element(await fact("Waypoint")).toHaveTextContent("Waypoint 2 of 5");
    await expect.element(page.getByRole("progressbar", { name: "Mission progress" })).toHaveAttribute("value", "20");
    // The map draws what this store holds (FleetMap's own test covers the drawing).
    await expect.poll(() => useMapPickStore(pinia).route).toEqual({ points: waypoints, current: 1 });
  });

  it("lists the history in time order and adds the new entries after a mission.updated", async () => {
    const entry = missionFaketory.event;
    const data = missionFaketory.eventData;
    // Given out of order on purpose.
    fakeDb.missions.addEvents(
      entry({ id: 2, ts: "2026-01-01T00:00:05Z", kind: "command", data: data({ type: "START_MISSION" }) }),
      entry({ id: 1, ts: "2026-01-01T00:00:00Z" }),
    );
    const { missions, id } = await renderDetail({ state: "DISPATCHING" });
    const entries = () => page.getByRole("list", { name: "Timeline" }).getByRole("listitem");
    await expect.element(entries().nth(0)).toMatchTextContent("Created: PLANNED");
    await expect.element(entries().nth(1)).toMatchTextContent("Command: START_MISSION");
    fakeDb.missions.addEvents(
      entry({ id: 3, ts: "2026-01-01T00:00:07Z", kind: "state_changed", data: data({ state: "ACTIVE" }) }),
      entry({ id: 4, ts: "2026-01-01T00:00:08Z", kind: "status", data: data({ state: "ACTIVE" }) }),
    );

    missions.applyEvent(fakeDb.missions.move(id, "ACTIVE"));

    await expect.element(entries().nth(2)).toMatchTextContent("State changed: ACTIVE");
    await expect.element(entries().nth(3)).toMatchTextContent("Drone status: ACTIVE");
    expect(entries().elements()).toHaveLength(4);
  });

  it.each(["COMPLETED", "ABORTED", "FAILED", "CANCELLED"] as const)(
    "removes the actions when a mission ends as %s",
    async (state) => {
      const { missions, id } = await renderDetail({ state: "ACTIVE" });
      await userEvent.click(button("Abort"));

      missions.applyEvent(fakeDb.missions.move(id, state, { failure_reason: state === "FAILED" ? "BATTERY_TOO_LOW" : null }));

      await expect.element(await fact("State")).toHaveTextContent(humanize(state));
      for (const name of ["Launch", "Cancel mission", "Abort", "Return home", "Land"]) {
        await expect.element(button(name)).not.toBeInTheDocument();
      }
      const reason = page.getByText("Failure reason: BATTERY_TOO_LOW");
      if (state === "FAILED") await expect.element(reason).toBeInTheDocument();
      else await expect.element(reason).not.toBeInTheDocument();
    },
  );

  it("shows a lost drone link and keeps the last progress", async () => {
    const { pinia } = await renderDetail({ state: "ACTIVE", progress_pct: 50, waypoint_index: 1 });

    useFleetStore(pinia).applyState(
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ link: "LOST", ts: "2026-01-01T00:01:00Z" }),
      }),
    );

    await expect.element(await fact("Drone link")).toHaveTextContent("Link lost");
    await expect.element(await fact("Progress")).toHaveTextContent("50%");
    await expect.element(await fact("Waypoint")).toHaveTextContent("Waypoint 2 of 2");
  });

  it("shows the server detail of a 409 and the mission as the server has it", async () => {
    worker.use(missionEndpoints.respondWith("start", 409, { detail: "Not allowed while the mission is CANCELLED." }));
    const { id } = await renderDetail();
    fakeDb.missions.move(id, "CANCELLED"); // someone else got there first

    await userEvent.click(button("Launch"));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed while the mission is CANCELLED.");
    await expect.element(await fact("State")).toHaveTextContent("Cancelled");
  });

  it("titles the page with the mission's name, or with its last waypoint when it has none", async () => {
    await renderDetail({ name: null });

    await expect.element(page.getByRole("heading", { name: "Mission to 32.02000, 34.80000" })).toBeInTheDocument();
  });

  it("renames the mission inline and shows the new title", async () => {
    const { id } = await renderDetail();
    await userEvent.click(button("Rename"));

    await userEvent.fill(page.getByRole("textbox", { name: "Mission name" }), "  Harbour run ");
    await userEvent.click(button("Save name"));

    await expect.element(page.getByRole("heading", { name: "Harbour run" })).toBeInTheDocument();
    await expect.element(page.getByRole("textbox", { name: "Mission name" })).not.toBeInTheDocument();
    expect(writes()).toEqual([{ action: "rename", id, body: { name: "Harbour run" } }]);
  });

  it("clears the name with an empty field and goes back to the computed title", async () => {
    const { id } = await renderDetail({ name: "Harbour run" });
    await userEvent.click(button("Rename"));
    await expect.element(page.getByRole("textbox", { name: "Mission name" })).toHaveValue("Harbour run");

    await userEvent.fill(page.getByRole("textbox", { name: "Mission name" }), "");
    await userEvent.click(button("Save name"));

    await expect.element(page.getByRole("heading", { name: "Mission to 32.02000, 34.80000" })).toBeInTheDocument();
    expect(writes()).toEqual([{ action: "rename", id, body: { name: null } }]);
  });

  it("shows the server's 422 next to the field and keeps the editor open", async () => {
    worker.use(missionEndpoints.respondWith("rename", 422, { fields: { name: ["Name has a control character"] } }));
    await renderDetail();
    await userEvent.click(button("Rename"));

    await userEvent.fill(page.getByRole("textbox", { name: "Mission name" }), "bad");
    await userEvent.click(button("Save name"));

    await expect.element(page.getByText("Name has a control character")).toBeInTheDocument();
    await expect.element(page.getByRole("textbox", { name: "Mission name" })).toBeInvalid();
  });

  it("cancels a rename with Escape without sending anything", async () => {
    await renderDetail();
    await userEvent.click(button("Rename"));

    await userEvent.keyboard("{Escape}");

    await expect.element(page.getByRole("textbox", { name: "Mission name" })).not.toBeInTheDocument();
    expect(writes()).toEqual([]);
  });

  it("saves a rename with Enter", async () => {
    await renderDetail();
    await userEvent.click(button("Rename"));

    await userEvent.keyboard("Night run{Enter}");

    await expect.element(page.getByRole("heading", { name: "Night run" })).toBeInTheDocument();
  });

  it.each(["PLANNED", "COMPLETED", "ABORTED", "FAILED", "CANCELLED"] as const)(
    "offers Delete on a %s mission",
    async (state) => {
      await renderDetail({ state });

      await expect.element(button("Delete mission")).toBeInTheDocument();
    },
  );

  it.each(["DISPATCHING", "ACTIVE"] as const)("disables Delete on a %s mission and says to abort it first", async (state) => {
    await renderDetail({ state });

    await expect.element(button("Delete mission")).toHaveAttribute("aria-disabled", "true");
    await expect.element(button("Delete mission")).toHaveAccessibleDescription("Abort the mission before deleting it");
    await expect.element(page.getByText("Abort the mission before deleting it")).toBeVisible();
  });

  it("keeps a disabled Delete reachable by keyboard and opens no dialog when it is pressed", async () => {
    await renderDetail({ state: "ACTIVE" });
    button("Delete mission").element().focus();

    await userEvent.keyboard("{Enter}");

    await expect.element(button("Delete mission")).toHaveFocus();
    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
  });

  it("disables the confirm button when the mission went live while the dialog was open", async () => {
    const { id, missions } = await renderDetail({ state: "PLANNED" });
    await userEvent.click(button("Delete mission"));

    missions.applyUpdate(missionFaketory.build({ id, state: "ACTIVE" }));

    await expect.element(page.getByRole("dialog")).toMatchTextContent("is live. Abort it first.");
    await expect.element(page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true })).toBeDisabled();
  });

  it("says to abort it first when the server answers 409 for a mission the page still showed as planned", async () => {
    const { id } = await renderDetail({ state: "PLANNED" });
    await userEvent.click(button("Delete mission"));
    fakeDb.missions.move(id, "ACTIVE");

    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("The mission is live. Abort it first");
  });

  it("closes the dialog and says so when someone else removed the mission meanwhile", async () => {
    const { id, missions } = await renderDetail({ state: "PLANNED" });
    await userEvent.click(button("Delete mission"));

    missions.applyRemoved(id);

    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    await expect.element(page.getByText("This mission was already removed")).toBeInTheDocument();
  });

  it("gives the focus back to Delete mission when the delete fails", async () => {
    worker.use(missionEndpoints.respondWith("remove", 403));
    await renderDetail({ state: "PLANNED" });
    await userEvent.click(button("Delete mission"));

    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    await expect.element(button("Delete mission")).toHaveFocus();
  });

  it("shows a viewer no Delete on a live mission", async () => {
    await renderDetail({ state: "ACTIVE" }, "viewer");

    await expect.element(button("Delete mission")).not.toBeInTheDocument();
    await expect.element(page.getByText("Abort the mission before deleting it")).not.toBeInTheDocument();
  });

  it("says a planned mission has not been launched in the confirmation", async () => {
    await renderDetail({ state: "PLANNED", name: "Harbour run" });

    await userEvent.click(button("Delete mission"));

    await expect.element(page.getByRole("dialog")).toMatchTextContent(
      '"Harbour run" has not been launched. It is removed for everyone and its history is hidden.',
    );
  });

  it("says a finished mission is finished in the confirmation", async () => {
    await renderDetail({ state: "COMPLETED", name: "Harbour run" });

    await userEvent.click(button("Delete mission"));

    await expect.element(page.getByRole("dialog")).toMatchTextContent(
      '"Harbour run" is finished. It is removed for everyone and its history is hidden.',
    );
  });

  it("says deleting a plan that waits for a drone to land also cancels the launch", async () => {
    const { missions } = await renderDetail({ state: "ACTIVE" });
    const saved = await missions.replaceLive("d1", missionFaketory.waypoints(1), null);
    if (!saved?.ok) throw new Error("the plan was not saved");
    missions.open(saved.mission.id);

    await userEvent.click(button("Delete mission"));

    await expect.element(page.getByRole("dialog")).toMatchTextContent(
      "Deleting it also cancels the launch that waits for Alpha to land.",
    );
  });

  it("asks before deleting, and deletes only after the confirmation", async () => {
    const { id, missions } = await renderDetail({ name: "Harbour run" });
    await userEvent.click(button("Delete mission"));
    await expect.element(page.getByRole("dialog", { name: "Delete the mission?" })).toBeInTheDocument();
    expect(writes()).toEqual([]);

    await userEvent.click(button("Delete"));

    await expect.poll(() => missions.byId.has(id)).toBe(false);
    expect(writes()).toEqual([{ action: "remove", id, body: null }]);
  });

  it("does not delete when the dialog is cancelled", async () => {
    await renderDetail();
    await userEvent.click(button("Delete mission"));

    await userEvent.click(button("Cancel"));

    await expect.element(page.getByRole("dialog", { name: "Delete the mission?" })).not.toBeInTheDocument();
    expect(writes()).toEqual([]);
  });

  it("tells the dispatcher to abort first when the server says the mission is live", async () => {
    worker.use(missionEndpoints.respondWith("remove", 409));
    await renderDetail();
    await userEvent.click(button("Delete mission"));

    await userEvent.click(button("Delete"));

    await expect.element(page.getByRole("alert")).toHaveTextContent("The mission is live. Abort it first");
  });

  it("treats a 404 on delete as already gone", async () => {
    worker.use(missionEndpoints.respondWith("remove", 404));
    const { id, missions } = await renderDetail();
    await userEvent.click(button("Delete mission"));

    await userEvent.click(button("Delete"));

    await expect.poll(() => missions.byId.has(id)).toBe(false);
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
  });

  it("shows that a plan launches when the drone lands while it waits for the old mission", async () => {
    const { missions } = await renderDetail({ state: "ACTIVE" });
    const saved = await missions.replaceLive("d1", missionFaketory.waypoints(1), null);
    if (!saved?.ok) throw new Error("the plan was not saved");

    missions.open(saved.mission.id);

    await expect.element(page.getByText("Launches when Alpha lands")).toBeInTheDocument();
  });


  it("offers a viewer neither Rename nor Delete", async () => {
    await renderDetail({}, "viewer");

    await expect.element(button("Rename")).not.toBeInTheDocument();
    await expect.element(button("Delete mission")).not.toBeInTheDocument();
  });

  it("announces a successful rename politely and puts the focus back on Rename", async () => {
    await renderDetail();
    await userEvent.click(button("Rename"));

    await userEvent.fill(page.getByRole("textbox", { name: "Mission name" }), "Night run");
    await userEvent.click(button("Save name"));

    await expect.element(page.getByText("Mission renamed to Night run")).toBeInTheDocument();
    await expect.element(button("Rename")).toHaveFocus();
  });

  it("puts the focus back on Rename when the rename is cancelled", async () => {
    await renderDetail();
    await userEvent.click(button("Rename"));

    await userEvent.click(button("Cancel"));

    await expect.element(button("Rename")).toHaveFocus();
  });

  it("shows an error and keeps the name when a rename is refused with 403", async () => {
    worker.use(missionEndpoints.respondWith("rename", 403));
    await renderDetail({ name: "Harbour run" });
    await userEvent.click(button("Rename"));

    await userEvent.fill(page.getByRole("textbox", { name: "Mission name" }), "Night run");
    await userEvent.click(button("Save name"));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    await expect.element(page.getByRole("heading", { name: "Harbour run" })).toBeInTheDocument();
  });

  it("shows an error and keeps the mission when a delete is refused with 403", async () => {
    worker.use(missionEndpoints.respondWith("remove", 403));
    const { id, missions } = await renderDetail();
    await userEvent.click(button("Delete mission"));

    await userEvent.click(button("Delete"));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    expect(missions.byId.has(id)).toBe(true);
  });


  it("offers a viewer no actions", async () => {
    await renderDetail({}, "viewer");

    await expect.element(button("Back to missions")).toBeInTheDocument();
    await expect.element(button("Launch")).not.toBeInTheDocument();
    await expect.element(button("Cancel mission")).not.toBeInTheDocument();
  });

  it("shows the time to the next stop and to the end of an active mission", async () => {
    const { pinia } = await renderDetail({ state: "ACTIVE", waypoint_index: 0, progress_pct: 10 });
    useFleetStore(pinia).applyState(
      droneStateEventFaketory.build({ drone_id: "d1", state: liveStateFaketory.build({ ts: "2026-01-01T00:02:00Z" }) }),
    );

    await expect.element(await fact("Next stop in")).toHaveTextContent("about 2 min");
    await expect.element(await fact("Mission ends in")).toHaveTextContent("about 4 min");
  });

  it("says unknown when the drone's link is lost", async () => {
    const { pinia } = await renderDetail({ state: "ACTIVE", waypoint_index: 0, progress_pct: 10 });
    useFleetStore(pinia).applyState(
      droneStateEventFaketory.build({ drone_id: "d1", state: liveStateFaketory.build({ link: "LOST", ts: "2026-01-01T00:02:00Z" }) }),
    );

    await expect.element(await fact("Next stop in")).toHaveTextContent("unknown");
  });

  it("shows no time for a mission that is not active", async () => {
    await renderDetail({ state: "PLANNED" });

    await expect.element(page.getByText("Next stop in", { exact: true })).not.toBeInTheDocument();
  });
});
