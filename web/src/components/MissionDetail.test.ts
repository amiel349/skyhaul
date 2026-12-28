import { droneFaketory, droneStateEventFaketory, liveStateFaketory, missionFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import type { Mission, User } from "../api/types";
import { humanize } from "./format";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useMissionsStore } from "../stores/missions";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { missionEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import MissionDetail from "./MissionDetail.vue";

/** The page of one mission of the drone "Alpha". */
async function renderDetail(over: Partial<Mission> = {}, role: User["role"] = "dispatcher") {
  const mission = missionFaketory.build(over);
  fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
  fakeDb.missions.add(mission);
  const { pinia } = await renderComponent(MissionDetail, { user: { role }, realtime: true });
  await useFleetStore(pinia).loadAll();
  const missions = useMissionsStore(pinia);
  missions.open(mission.id);
  await expect.element(page.getByText("Alpha", { exact: true })).toBeInTheDocument();
  await expect.element(page.getByText("Drone", { exact: true })).toBeInTheDocument();
  return { pinia, missions, id: mission.id };
}

afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow
const button = (name: string) => page.getByRole("button", { name, exact: true });
const item = (name: string) => page.getByRole("menuitem", { name, exact: true });
/** The state chip in the header, found by the enum it stands for (its tooltip): "Planned" is PLANNED. */
const state = (word: string) => page.getByTitle(word.toUpperCase(), { exact: true });
/** The outcome line of a finished mission: "Completed 4 min ago". */
const outcome = (word: string) => page.getByRole("paragraph").filter({ hasText: word });
/** A time this many minutes before now, so the relative text is stable. */
const minutesAgo = (minutes: number): string => new Date(Date.now() - minutes * 60_000).toISOString();
/** The header's ⋯ menu, then Delete mission. */
async function chooseDelete(): Promise<void> {
  await userEvent.click(button("More actions for this mission"));
  await userEvent.click(item("Delete mission"));
}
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
    await expect.element(state("Planned")).toBeInTheDocument();
    await expect.poll(writes).toHaveLength(1);
    open();
    await expect.element(state("Dispatching")).toBeInTheDocument();
    expect(writes()).toEqual([{ action: "start", id, body: null }]);
  });

  it("cancels a planned mission", async () => {
    const { id } = await renderDetail();

    await userEvent.click(button("Cancel mission"));

    await expect.element(state("Cancelled")).toBeInTheDocument();
    await expect.element(button("Launch")).not.toBeInTheDocument();
    expect(writes()).toEqual([{ action: "cancel", id, body: null }]);
  });

  it.each([
    ["Return home", "RETURN_HOME"],
    ["Land", "LAND"],
  ])("asks to confirm, then aborts an active mission with %s", async (choice, action) => {
    const { id } = await renderDetail({ state: "ACTIVE" });
    await userEvent.click(button("Abort"));
    await userEvent.click(item(choice));
    await expect.element(page.getByRole("dialog", { name: "Abort the mission?" })).toBeInTheDocument();
    expect(writes()).toEqual([]);

    await userEvent.click(button("Abort mission"));

    await expect.element(page.getByText("Abort sent. Waiting for the drone.")).toBeInTheDocument();
    await expect.element(state("Active")).toBeInTheDocument();
    expect(writes()).toEqual([{ action: "abort", id, body: { action } }]);
  });

  it.each([
    ["OUT_OF_BOUNDS", "the target is outside the geofence"],
    ["BATTERY_TOO_LOW", "battery is critical"],
  ] as const)("shows why Go to was refused (%s) while the mission keeps running", async (reason, detail) => {
    const { pinia, id } = await renderDetail({ name: "Harbour run", state: "ACTIVE" });
    await userEvent.click(button("Abort"));
    await userEvent.click(item("Go to a point"));
    useMapPickStore(pinia).pick(32.08, 34.81);
    await page.getByRole("textbox", { name: "Altitude (m)" }).fill("30");
    await userEvent.click(button("Review Go to"));
    await userEvent.click(button("Abort and go to"));
    await expect.element(page.getByText("Go to sent. Waiting for the drone.")).toBeVisible();
    expect(writes()).toEqual([
      { action: "abort", id, body: { action: "GOTO", target: { lat: 32.08, lon: 34.81, altitude_m: 30 } } },
    ]);

    const command = fakeDb.commands.forDrone("d1")[0]!;
    fakeSocket.push("command.updated", { ...command, status: "NACKED", nack_reason: reason, nack_detail: detail });

    await expect.element(page.getByRole("alert")).toMatchTextContent(detail);
    await expect.element(state("Active")).toBeVisible();
  });

  it("shows the progress, the waypoint and the route as mission.updated arrives", async () => {
    const waypoints = missionFaketory.waypoints(5);
    const { pinia, id } = await renderDetail({ state: "ACTIVE", waypoints });

    fakeSocket.push("mission.updated", fakeDb.missions.move(id, "ACTIVE", { progress_pct: 20, waypoint_index: 1 }));

    await expect.element(await fact("Progress")).toHaveTextContent("20%");
    await expect.element(await fact("Waypoint")).toHaveTextContent("Waypoint 2 of 5");
    await expect.element(page.getByRole("progressbar", { name: "Mission progress" })).toHaveAttribute("value", "20");
    // The map draws what this store holds (FleetMap's own test covers the drawing).
    await expect.poll(() => useMapPickStore(pinia).route).toEqual({ points: waypoints, current: 1 });
  });

  it("shows Completed and 100% when the drone finishes while the page is open", async () => {
    const { id } = await renderDetail({ state: "ACTIVE" });
    await expect.element(state("Active")).toBeInTheDocument();

    fakeSocket.push("mission.updated", fakeDb.missions.move(id, "COMPLETED", { progress_pct: 100 }));

    await expect.element(state("Completed")).toBeInTheDocument();
    await expect.element(await fact("Progress")).toHaveTextContent("100%");
  });

  it("lists the history in time order and adds the new entries after a mission.updated", async () => {
    const entry = missionFaketory.event;
    const data = missionFaketory.eventData;
    // Given out of order on purpose.
    fakeDb.missions.addEvents(
      entry({ id: 2, ts: "2026-01-01T00:00:05Z", kind: "command", data: data({ type: "START_MISSION" }) }),
      entry({ id: 1, ts: "2026-01-01T00:00:00Z" }),
    );
    const { id } = await renderDetail({ state: "DISPATCHING" });
    const entries = () => page.getByRole("list", { name: "Timeline" }).getByRole("listitem");
    await expect.element(entries().nth(0)).toMatchTextContent("Mission created: Planned");
    await expect.element(entries().nth(1)).toMatchTextContent("Start mission requested");
    await userEvent.hover(page.getByText("Start mission requested", { exact: true }));
    await expect.element(page.getByRole("tooltip")).toHaveTextContent("command · type START_MISSION");
    fakeDb.missions.addEvents(
      entry({ id: 3, ts: "2026-01-01T00:00:07Z", kind: "state_changed", data: data({ state: "ACTIVE" }) }),
      entry({ id: 4, ts: "2026-01-01T00:00:08Z", kind: "status", data: data({ state: "ACTIVE" }) }),
    );

    fakeSocket.push("mission.updated", fakeDb.missions.move(id, "ACTIVE"));

    await expect.element(entries().nth(2)).toMatchTextContent("State changed: Active");
    await expect.element(entries().nth(3)).toMatchTextContent("Drone reported: Active");
    expect(entries().elements()).toHaveLength(4);
  });

  it.each(["COMPLETED", "ABORTED", "FAILED", "CANCELLED"] as const)(
    "removes the actions when a mission ends as %s",
    async (state) => {
      const { id } = await renderDetail({ state: "ACTIVE" });
      await userEvent.click(button("Abort"));

      fakeSocket.push("mission.updated", fakeDb.missions.move(id, state, { failure_reason: state === "FAILED" ? "BATTERY_TOO_LOW" : null }));

      await expect.element(page.getByTitle(state, { exact: true })).toHaveTextContent(humanize(state));
      for (const name of ["Launch", "Cancel mission", "Abort"]) {
        await expect.element(button(name)).not.toBeInTheDocument();
      }
      for (const name of ["Return home", "Land"]) {
        await expect.element(item(name)).not.toBeInTheDocument();
      }
      const reason = page.getByText("Failure reason: BATTERY_TOO_LOW");
      if (state === "FAILED") await expect.element(reason).toBeInTheDocument();
      else await expect.element(reason).not.toBeInTheDocument();
    },
  );

  it("shows a lost drone link and keeps the last progress", async () => {
    await renderDetail({ state: "ACTIVE", progress_pct: 50, waypoint_index: 1 });

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ link: "LOST", ts: "2026-01-01T00:01:00Z" }),
      }),
    );

    await expect.element(page.getByText("Drone link lost. This is the last progress received.")).toBeInTheDocument();
    await expect.element(await fact("Progress")).toHaveTextContent("50%");
    await expect.element(await fact("Waypoint")).toHaveTextContent("Waypoint 2 of 2");
  });

  it("shows the server detail of a 409 and the mission as the server has it", async () => {
    worker.use(missionEndpoints.respondWith("start", 409, { detail: "Not allowed while the mission is CANCELLED." }));
    const { id } = await renderDetail();
    fakeDb.missions.move(id, "CANCELLED"); // someone else got there first

    await userEvent.click(button("Launch"));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed while the mission is CANCELLED.");
    await expect.element(state("Cancelled")).toBeInTheDocument();
  });

  it("titles the page with the mission's name, or with the drone and the number of stops when it has none", async () => {
    await renderDetail({ name: null });

    await expect.element(page.getByRole("heading", { name: "Alpha · 2 stops" })).toBeInTheDocument();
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

    await expect.element(page.getByRole("heading", { name: "Alpha · 2 stops" })).toBeInTheDocument();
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
    "offers Delete mission in the menu of a %s mission",
    async (state) => {
      await renderDetail({ state });

      await userEvent.click(button("More actions for this mission"));

      await expect.element(item("Delete mission")).toBeInTheDocument();
    },
  );

  it.each(["DISPATCHING", "ACTIVE"] as const)("hides Delete on a %s mission and repeats no abort-first sentence", async (state) => {
    await renderDetail({ state });

    await expect.element(button("More actions for this mission")).not.toBeInTheDocument();
    await expect.element(page.getByText(/Abort the mission before deleting it/)).not.toBeInTheDocument();
  });

  it("disables the confirm button when the mission went live while the dialog was open", async () => {
    const { id } = await renderDetail({ state: "PLANNED" });
    await chooseDelete();

    fakeSocket.push("mission.updated", missionFaketory.build({ id, state: "ACTIVE" }));

    await expect.element(page.getByRole("dialog")).toMatchTextContent("is live. Abort it first.");
    await expect.element(page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true })).toBeDisabled();
  });

  it("says to abort it first when the server answers 409 for a mission the page still showed as planned", async () => {
    const { id } = await renderDetail({ state: "PLANNED" });
    await chooseDelete();
    fakeDb.missions.move(id, "ACTIVE");

    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("The mission is live. Abort it first");
  });

  it("closes the dialog and says so when someone else removed the mission meanwhile", async () => {
    const { id } = await renderDetail({ state: "PLANNED" });
    await chooseDelete();

    fakeSocket.push("mission.removed", { id, drone_id: "d1" });

    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    await expect.element(page.getByText("This mission was already removed")).toBeInTheDocument();
  });

  it("gives the focus back to the menu button when the delete fails", async () => {
    worker.use(missionEndpoints.respondWith("remove", 403));
    await renderDetail({ state: "PLANNED" });
    await chooseDelete();

    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    await expect.element(button("More actions for this mission")).toHaveFocus();
  });

  it("shows a viewer no Delete on a live mission", async () => {
    await renderDetail({ state: "ACTIVE" }, "viewer");

    await expect.element(button("More actions for this mission")).not.toBeInTheDocument();
  });

  it("says a planned mission has not been launched in the confirmation", async () => {
    await renderDetail({ state: "PLANNED", name: "Harbour run" });

    await chooseDelete();

    await expect.element(page.getByRole("dialog")).toMatchTextContent(
      '"Harbour run" has not been launched. It is removed for everyone and its history is hidden.',
    );
  });

  it("says a finished mission is finished in the confirmation", async () => {
    await renderDetail({ state: "COMPLETED", name: "Harbour run" });

    await chooseDelete();

    await expect.element(page.getByRole("dialog")).toMatchTextContent(
      '"Harbour run" is finished. It is removed for everyone and its history is hidden.',
    );
  });

  it("says deleting a plan that waits for a drone to land also cancels the launch", async () => {
    const { id, missions } = await renderDetail({ state: "ACTIVE" });
    const saved = await missions.replaceLive("d1", id, missionFaketory.waypoints(1), null);
    if (!saved?.ok) throw new Error("the plan was not saved");
    missions.open(saved.mission.id);

    await chooseDelete();

    await expect.element(page.getByRole("dialog")).toMatchTextContent(
      "Deleting it also cancels the launch that waits for Alpha to land.",
    );
  });

  it("asks before deleting, and deletes only after the confirmation", async () => {
    const { id, missions } = await renderDetail({ name: "Harbour run" });
    await chooseDelete();
    await expect.element(page.getByRole("dialog", { name: "Delete the mission?" })).toBeInTheDocument();
    expect(writes()).toEqual([]);

    await userEvent.click(button("Delete"));

    await expect.poll(() => missions.byId.has(id)).toBe(false);
    expect(writes()).toEqual([{ action: "remove", id, body: null }]);
  });

  it("does not delete when the dialog is cancelled", async () => {
    await renderDetail();
    await chooseDelete();

    await userEvent.click(button("Cancel"));

    await expect.element(page.getByRole("dialog", { name: "Delete the mission?" })).not.toBeInTheDocument();
    expect(writes()).toEqual([]);
  });

  it("tells the dispatcher to abort first when the server says the mission is live", async () => {
    worker.use(missionEndpoints.respondWith("remove", 409));
    await renderDetail();
    await chooseDelete();

    await userEvent.click(button("Delete"));

    await expect.element(page.getByRole("alert")).toHaveTextContent("The mission is live. Abort it first");
  });

  it("treats a 404 on delete as already gone", async () => {
    worker.use(missionEndpoints.respondWith("remove", 404));
    const { id, missions } = await renderDetail();
    await chooseDelete();

    await userEvent.click(button("Delete"));

    await expect.poll(() => missions.byId.has(id)).toBe(false);
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
  });

  it("shows that a plan launches when the drone lands while it waits for the old mission", async () => {
    const { id, missions } = await renderDetail({ state: "ACTIVE" });
    const saved = await missions.replaceLive("d1", id, missionFaketory.waypoints(1), null);
    if (!saved?.ok) throw new Error("the plan was not saved");

    missions.open(saved.mission.id);

    await expect.element(page.getByText("Launches when Alpha lands")).toBeInTheDocument();
  });


  it("offers a viewer neither Rename nor Delete", async () => {
    await renderDetail({}, "viewer");

    await expect.element(button("Rename")).not.toBeInTheDocument();
    await expect.element(button("More actions for this mission")).not.toBeInTheDocument();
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
    await chooseDelete();

    await userEvent.click(button("Delete"));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    expect(missions.byId.has(id)).toBe(true);
  });


  it("offers a viewer no actions", async () => {
    await renderDetail({}, "viewer");

    await expect.element(button("Dismiss details")).toBeInTheDocument();
    await expect.element(button("Launch")).not.toBeInTheDocument();
    await expect.element(button("Abort")).not.toBeInTheDocument();
    await expect.element(button("Cancel mission")).not.toBeInTheDocument();
  });

  it("shows the time to the next stop and to the end of an active mission", async () => {
    await renderDetail({ state: "ACTIVE", waypoint_index: 0, progress_pct: 10 });
    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({ drone_id: "d1", state: liveStateFaketory.build({ ts: "2026-01-01T00:02:00Z" }) }),
    );

    await expect.element(await fact("Next stop in")).toHaveTextContent("about 2 min");
    await expect.element(await fact("Mission ends in")).toHaveTextContent("about 4 min");
  });

  it("says unknown when the drone's link is lost", async () => {
    await renderDetail({ state: "ACTIVE", waypoint_index: 0, progress_pct: 10 });
    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({ drone_id: "d1", state: liveStateFaketory.build({ link: "LOST", ts: "2026-01-01T00:02:00Z" }) }),
    );

    await expect.element(await fact("Next stop in")).toHaveTextContent("unknown");
  });

  it("shows no time for a mission that is not active", async () => {
    await renderDetail({ state: "PLANNED" });

    await expect.element(page.getByText("Next stop in", { exact: true })).not.toBeInTheDocument();
  });

  it("puts back, title, rename and state in one header", async () => {
    await renderDetail({ name: "Harbour run" });

    await expect.element(button("Dismiss details")).toBeVisible();
    await expect.element(page.getByRole("heading", { name: "Harbour run" })).toBeVisible();
    await expect.element(button("Rename")).toBeVisible();
    await expect.element(state("Planned")).toBeVisible();
  });

  it("shows the stops of a planned mission and Launch, with no progress and no No data", async () => {
    await renderDetail({ state: "PLANNED", waypoint_index: null, progress_pct: null, waypoints: [{ lat: 32.0483, lon: 34.7925, altitude_m: 30 }] });

    await expect.element(page.getByRole("list", { name: "Stops" })).toHaveTextContent("1 · 32.0483, 34.7925 · 30 m");
    await expect.element(button("Launch")).toBeVisible();
    await expect.element(page.getByText("Progress", { exact: true })).not.toBeInTheDocument();
    await expect.element(page.getByRole("progressbar")).not.toBeInTheDocument();
    await expect.element(page.getByText("No data")).not.toBeInTheDocument();
  });

  it.each([
    ["COMPLETED", "Completed"],
    ["ABORTED", "Aborted"],
    ["FAILED", "Failed"],
    ["CANCELLED", "Cancelled"],
  ] as const)("says at the top how and when a %s mission ended", async (stateName, word) => {
    await renderDetail({ state: stateName, ended_at: minutesAgo(4) });

    await expect.element(outcome(`${word} 4 min ago`)).toBeVisible();
  });

  it("shows the exact end time in UTC and local in a tooltip on the outcome line", async () => {
    await renderDetail({ state: "COMPLETED", ended_at: "2026-03-04T05:06:07Z" });
    await expect.element(outcome("Completed")).toBeVisible();

    outcome("Completed").getByRole("time").element().focus();

    await expect.element(page.getByRole("tooltip")).toMatchTextContent(/2026-03-04 05:06:07 UTC · local/);
  });

  it("shows the timeline with relative times", async () => {
    fakeDb.missions.addEvents(missionFaketory.event({ id: 1, ts: minutesAgo(2) }));
    await renderDetail({ state: "DISPATCHING" });

    await expect.element(page.getByRole("list", { name: "Timeline" }).getByRole("listitem").first()).toMatchTextContent("2 min ago");
  });

  it("offers Return home and Land in an Abort menu that the keyboard walks, then asks to confirm", async () => {
    const { id } = await renderDetail({ state: "ACTIVE" });
    button("Abort").element().focus();

    await userEvent.keyboard("{ArrowDown}");
    await expect.element(item("Return home")).toHaveFocus();
    await userEvent.keyboard("{ArrowDown}");
    await expect.element(item("Land")).toHaveFocus();
    await userEvent.keyboard("{Enter}");

    await expect.element(page.getByRole("dialog", { name: "Abort the mission?" })).toMatchTextContent("Alpha will stop the mission and land where it is.");
    expect(writes()).toEqual([]);
    await userEvent.click(button("Abort mission"));
    await expect.poll(writes).toEqual([{ action: "abort", id, body: { action: "LAND" } }]);
  });

  it("closes the Abort menu with Escape and gives the focus back to the button", async () => {
    await renderDetail({ state: "ACTIVE" });
    await userEvent.click(button("Abort"));

    await userEvent.keyboard("{Escape}");

    await expect.element(item("Land")).not.toBeInTheDocument();
    await expect.element(button("Abort")).toHaveFocus();
  });

  it("shows a chip that the plan launches when the drone lands, with Cancel that stops the wait and keeps the plan", async () => {
    const { id, missions } = await renderDetail({ state: "ACTIVE" });
    const saved = await missions.replaceLive("d1", id, missionFaketory.waypoints(1), null);
    if (!saved?.ok) throw new Error("the plan was not saved");
    missions.open(saved.mission.id);
    await expect.element(page.getByText("Launches when Alpha lands")).toBeVisible();

    await userEvent.click(button("Cancel the launch"));

    await expect.element(page.getByText("Launches when Alpha lands")).not.toBeInTheDocument();
    await expect.element(state("Planned")).toBeInTheDocument();
    expect(missions.waiting.has(saved.mission.id)).toBe(false);
  });

  it("shows no Cancel on the waiting chip to a viewer", async () => {
    const { missions } = await renderDetail({ state: "ACTIVE" }, "viewer");
    missions.waiting.set("m-plan", { droneId: "d1", oldId: "x" });
    fakeDb.missions.add(missionFaketory.build({ id: "m-plan", drone_id: "d1" }));
    missions.open("m-plan");

    await expect.element(page.getByText("Launches when Alpha lands")).toBeVisible();
    await expect.element(button("Cancel the launch")).not.toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations for a planned and an active mission in the %s theme", async (theme) => {
    useTheme(theme);
    await renderDetail({ state: "ACTIVE", progress_pct: 40, waypoint_index: 1, started_at: minutesAgo(3) });
    await userEvent.click(button("Abort"));

    expect(await axeViolations()).toEqual([]);
  });

  it("has no accessibility violations for a finished mission with its outcome", async () => {
    await renderDetail({ state: "FAILED", failure_reason: "BATTERY_TOO_LOW", ended_at: minutesAgo(4) });

    expect(await axeViolations()).toEqual([]);
  });

  it("does not overflow a 390 px screen", async () => {
    await page.viewport(390, 1100);
    await renderDetail({ state: "PLANNED", name: "A long harbour run to the far north pier and back again" });

    await expect.element(button("Launch")).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });

  it("keeps the Stops list as the dispatcher left it when a plan is launched", async () => {
    const { id } = await renderDetail({ state: "PLANNED" });
    const toggle = page.getByRole("button", { name: /^Stops/ });
    await expect.element(toggle).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(toggle);
    await expect.element(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);

    fakeSocket.push("mission.updated", fakeDb.missions.move(id, "ACTIVE"));

    await expect.element(state("Active")).toBeInTheDocument();
    await expect.element(toggle).toHaveAttribute("aria-expanded", "true");
  });
});
