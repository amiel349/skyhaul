import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { commandFaketory, missionFaketory } from "../../tests/faketories";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useMapPickStore } from "../stores/mapPick";
import { useSelectionStore } from "../stores/selection";
import { useMissionsStore } from "../stores/missions";
import { worker } from "../../tests/worker";
import { renderComponent } from "../../tests/render";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { liveStateFaketory } from "../../tests/faketories";
import { commandEndpoints } from "../../tests/fake-endpoints";
import CommandForm from "./CommandForm.vue";

async function renderForm(linkLost = false) {
  const { pinia } = await renderComponent(CommandForm, {
    props: { droneId: "d1", linkLost, liveState: null },
    user: { role: "dispatcher" },
    realtime: true,
  });
  return useCommandsStore(pinia);
}

/** A form for a drone with a known state, with live updates arriving. */
async function renderFor(over: Parameters<typeof liveStateFaketory.build>[0]) {
  const view = await renderComponent(CommandForm, {
    props: { droneId: "d1", linkLost: false, liveState: liveStateFaketory.build(over) },
    user: { role: "dispatcher" },
    realtime: true,
  });
  const connection = useConnectionStore(view.pinia);
  connection.set("live");
  return { view, connection };
}

async function renderGoTo() {
  const { pinia } = await renderComponent(CommandForm, {
    props: { droneId: "d1", linkLost: false, liveState: null },
    user: { role: "dispatcher" },
    realtime: true,
  });
  await choose("GOTO");
  return useMapPickStore(pinia);
}

const type = () => page.getByRole("combobox", { name: "Command" });
const more = () => page.getByRole("button", { name: "More commands" });
const quick = (name: string) => page.getByRole("group", { name: "Quick actions" }).getByRole("button", { name });
/** Pick a command from More commands, which folds the full list away. */
async function choose(value: string) {
  if (more().element().getAttribute("aria-expanded") === "false") await userEvent.click(more());
  await userEvent.selectOptions(type(), value);
}
const send = () => page.getByRole("button", { name: /^Send/ });
const field = (label: string) => page.getByRole("textbox", { name: label });
const pickButton = () => page.getByRole("button", { name: "Pick on map" });
const alertText = (text: string) => page.getByRole("alert").filter({ hasText: text });

const flyToButton = () => page.getByRole("button", { name: "Arm, take off and go", exact: true });

async function fillFlyTo(): Promise<void> {
  await userEvent.click(page.getByRole("button", { name: "Arm, take off and go…", exact: true }));
  await field("Latitude (deg)").fill("32.07");
  await field("Longitude (deg)").fill("34.81");
  await field("Altitude (m)").fill("30");
}

describe("CommandForm", () => {
  it("offers the six direct commands under More commands, and never START_MISSION", async () => {
    await renderForm();
    await userEvent.click(more());

    const options = page.getByRole("option").elements().map((o) => (o as HTMLOptionElement).value);
    expect(options).toEqual(["ARM", "TAKEOFF", "GOTO", "RETURN_HOME", "LAND", "SET_SPEED"]);
  });

  it("shows the payload inputs of the picked type and posts {type, payload}", async () => {
    await renderForm();

    await choose("GOTO");
    await field("Latitude (deg)").fill("32.1");
    await field("Longitude (deg)").fill("34.8");
    await field("Altitude (m)").fill("30");
    await send().click();

    await expect.poll(() => fakeDb.commands.requests.length).toBe(1);
    expect(fakeDb.commands.requests[0]?.droneId).toBe("d1");
    expect(fakeDb.commands.requests[0]?.body).toEqual({ type: "GOTO", payload: { lat: 32.1, lon: 34.8, altitude_m: 30 } });
  });

  it("sends a landed drone one fly-to request with the destination, altitude and optional speed", async () => {
    await renderFor({ flight_state: "LANDED" });
    await fillFlyTo();
    await field("Speed (optional) (m/s)").fill("12");

    await flyToButton().click();

    await expect.element(page.getByText("Arm sent. Waiting for the drone.")).toBeVisible();
    expect(fakeDb.commands.flyToRequests).toEqual([{
      droneId: "d1", body: { lat: 32.07, lon: 34.81, altitude_m: 30, speed_mps: 12 },
    }]);
    expect(fakeDb.commands.requests).toEqual([]);
  });

  it("shows the first refusal once, even when later steps report first", async () => {
    await renderFor({ flight_state: "LANDED" });
    await fillFlyTo();
    await flyToButton().click();
    await expect.element(page.getByText("Arm sent. Waiting for the drone.")).toBeVisible();
    const [arm, ...remaining] = fakeDb.commands.forDrone("d1");
    expect.assert(arm);

    for (const command of remaining) {
      fakeSocket.push("command.updated", { ...command, status: "NACKED", nack_reason: "INVALID_STATE" });
    }
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
    fakeSocket.push("command.updated", { ...arm, status: "NACKED", nack_reason: "BATTERY_TOO_LOW" });

    await expect.element(page.getByRole("alert")).toHaveTextContent(
      "The drone refused Arm. Battery too low. The remaining steps were refused.",
    );
  });

  it.each([
    { status: 409, options: {}, message: "This action requires a landed drone. If it is airborne, use Send Go to." },
    { status: 429, options: { retryAfter: 12 }, message: "Too many commands, wait 12 s" },
    {
      status: 503, options: { confirmed: 1, dispatchUncertain: true },
      message: "The broker confirmed 1 of 3 commands. The unconfirmed commands may still reach the drone. Check the command log before sending again.",
    },
    {
      status: 503, options: { confirmed: 2, dispatchUncertain: false },
      message: "The broker confirmed 2 of 3 commands. Only the confirmed commands can reach the drone. Check the command log before sending again.",
    },
  ])("explains a $status fly-to response and keeps the draft ($message)", async ({ status, options, message }) => {
    worker.use(commandEndpoints.flyToRespondWith(status, options));
    await renderFor({ flight_state: "LANDED" });
    await fillFlyTo();

    await flyToButton().click();

    await expect.element(alertText(message)).toBeVisible();
    await expect.element(field("Latitude (deg)")).toHaveValue("32.07");
    await expect.element(field("Altitude (m)")).toHaveValue("30");
    expect(fakeDb.commands.requests).toEqual([]);
    expect(fakeDb.commands.flyToRequests).toHaveLength(1);
  });

  it("shows outside-area errors at the two fly-to coordinate fields", async () => {
    worker.use(commandEndpoints.flyToRespondWith(422, {
      detail: "Validation failed",
      fields: { lat: ["Outside the demo area."], lon: ["Outside the demo area."] },
    }));
    await renderFor({ flight_state: "LANDED" });
    await fillFlyTo();
    await field("Latitude (deg)").fill("32.03");

    await flyToButton().click();

    await expect.element(field("Latitude (deg)")).toHaveAccessibleDescription("Outside the demo area.");
    await expect.element(field("Longitude (deg)")).toHaveAccessibleDescription("Outside the demo area.");
    await expect.element(field("Latitude (deg)")).toHaveValue("32.03");
    expect(fakeDb.commands.requests).toEqual([]);
  });

  it("adds a SENT row to the drone's command list on 202", async () => {
    const store = await renderForm();

    await send().click();

    await expect.poll(() => store.forDrone("d1").map((c) => c.status)).toEqual(["SENT"]);
  });

  it("blocks an empty required field and an out-of-range number without calling the API", async () => {
    await renderForm();
    await choose("TAKEOFF");

    await send().click();
    await expect.element(field("Altitude (m)")).toHaveAccessibleDescription("Required");

    await field("Altitude (m)").fill("500");
    await send().click();
    await expect.element(field("Altitude (m)")).toHaveAccessibleDescription(expect.stringContaining("Must be 5 to 120"));
    expect(fakeDb.commands.requests).toHaveLength(0);
  });

  it("shows the server's field errors next to the inputs on 422", async () => {
    worker.use(
      commandEndpoints.respondWith(422, {
        detail: "Invalid payload",
        fields: { "payload.altitude_m": ["Too high for this drone"] },
      }),
    );
    await renderForm();
    await choose("TAKEOFF");
    await field("Altitude (m)").fill("30");

    await send().click();

    await expect.element(field("Altitude (m)")).toHaveAccessibleDescription("Too high for this drone");
    await expect.element(alertText("Invalid payload")).toHaveTextContent("Invalid payload");
  });

  it("says Too many commands, wait, with the Retry-After seconds, on 429", async () => {
    worker.use(commandEndpoints.respondWith(429, { retryAfter: 12, detail: "Slow down" }));
    await renderForm();

    await send().click();

    await expect.element(page.getByRole("alert")).toMatchTextContent("Too many commands, wait 12 s");
  });

  it("shows an error and adds no row on 503 command_not_sent", async () => {
    worker.use(commandEndpoints.respondWith(503, { detail: "The broker did not confirm" }));
    const store = await renderForm();

    await send().click();

    await expect.element(page.getByRole("alert")).toHaveTextContent("The broker did not confirm");
    expect(store.forDrone("d1")).toHaveLength(0);
  });

  it("says Not allowed when the server answers 403, and adds no row", async () => {
    worker.use(commandEndpoints.respondWith(403, { detail: "The role lacks the permission." }));
    await renderForm();

    await userEvent.click(send());

    await expect.element(alertText("Not allowed")).toBeInTheDocument();
    expect(fakeDb.commands.forDrone("d1")).toEqual([]);
  });

  it("shows the server detail on 409", async () => {
    worker.use(commandEndpoints.respondWith(409, { detail: "Drone is on a mission" }));
    await renderForm();

    await send().click();

    await expect.element(page.getByRole("alert")).toHaveTextContent("Drone is on a mission");
  });

  it("says once, beside Send, that a lost link may not get the command through, and still lets the dispatcher send", async () => {
    await renderForm(true);

    await expect.element(page.getByRole("status")).toMatchTextContent("may not receive");
    await expect.element(send()).toBeEnabled();
  });

  it("disables Send until the answer, and a retry reuses the Idempotency-Key", async () => {
    let release = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    worker.use(commandEndpoints.respondWith(503, { detail: "The broker did not confirm", gate }));
    await renderForm();

    await send().click();
    await expect.element(send()).toBeDisabled();
    await expect.element(send()).toMatchTextContent("Sending…");
    release();
    await expect.element(send()).toBeEnabled();

    worker.use(commandEndpoints.respondWith(202));
    await send().click();

    await expect.poll(() => fakeDb.commands.requests.length).toBe(2);
    expect(fakeDb.commands.requests[0]?.idempotencyKey).toBeTruthy();
    expect(fakeDb.commands.requests[1]?.idempotencyKey).toBe(fakeDb.commands.requests[0]?.idempotencyKey);
  });

  it("offers Pick on map only for GoTo, and the button toggles pick mode and shows it with aria-pressed", async () => {
    const pick = await renderGoTo();
    await expect.element(pickButton()).toHaveAttribute("aria-pressed", "false");

    await pickButton().click();
    await expect.element(pickButton()).toHaveAttribute("aria-pressed", "true");
    expect(pick.active).toBe(true);
    await pickButton().click();

    await expect.element(pickButton()).toHaveAttribute("aria-pressed", "false");
    expect(pick.active).toBe(false);
    await choose("TAKEOFF");
    await expect.element(pickButton()).not.toBeInTheDocument();
  });

  it("fills latitude and longitude to 6 decimals from a picked point, while typed altitude still sends", async () => {
    const pick = await renderGoTo();

    pick.pick(32.123456789, 34.8);
    await field("Altitude (m)").fill("30");
    await send().click();

    await expect.element(field("Latitude (deg)")).toHaveValue("32.123457");
    await expect.element(field("Longitude (deg)")).toHaveValue("34.800000");
    await expect.poll(() => fakeDb.commands.requests.length).toBe(1);
    expect(fakeDb.commands.requests[0]?.body).toEqual({
      type: "GOTO",
      payload: { lat: 32.123457, lon: 34.8, altitude_m: 30 },
    });
  });

  it("blocks a picked longitude past the range and removes the marker, while a typed value moves it", async () => {
    const pick = await renderGoTo();
    await field("Altitude (m)").fill("30");

    pick.pick(32.1, 190.5);
    await send().click();

    await expect.element(field("Longitude (deg)")).toHaveAccessibleDescription(expect.stringContaining("Must be -180 to 180"));
    expect(fakeDb.commands.requests).toHaveLength(0);
    expect(pick.target).toBeNull();
    await field("Longitude (deg)").fill("34.5");
    await expect.poll(() => pick.target).toEqual({ lat: 32.1, lon: 34.5, altitude_m: 30 });
  });

  it("keeps the target after failed sends and drops it only when the drone accepts the retry", async () => {
    worker.use(commandEndpoints.respondWith(503, { detail: "The broker did not confirm" }));
    const pick = await renderGoTo();
    pick.pick(32.1, 34.8);
    await field("Altitude (m)").fill("30");

    await send().click();
    await expect.element(page.getByRole("alert")).toHaveTextContent("The broker did not confirm");
    expect(pick.target).toEqual({ lat: 32.1, lon: 34.8, altitude_m: 30 });
    worker.use(commandEndpoints.respondWith(202));
    await send().click();

    await expect.element(page.getByTestId("command-result")).toMatchTextContent("Waiting for the drone");
    const id = fakeDb.commands.forDrone("d1")[0]!.id;
    fakeSocket.push("command.updated", commandFaketory.build({ id, type: "GOTO", status: "NACKED", nack_reason: "MISSION_ACTIVE" }));
    await expect.element(page.getByRole("alert")).toMatchTextContent("Mission active");
    await expect.element(field("Altitude (m)")).toHaveValue("30");
    expect(pick.target).toEqual({ lat: 32.1, lon: 34.8, altitude_m: 30 });

    await send().click();
    await expect.element(page.getByTestId("command-result")).toMatchTextContent("Waiting for the drone");
    const retry = fakeDb.commands.forDrone("d1").find((row) => row.id !== id)!;
    fakeSocket.push("command.updated", commandFaketory.build({ id: retry.id, type: "GOTO", status: "ACKED" }));
    await expect.poll(() => pick.target).toBeNull();
  });

  it("sends the quick action that is pressed: Return home, Land or Go to", async () => {
    await renderForm();

    await userEvent.click(quick("Return home"));
    await expect.element(quick("Return home")).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(send());

    await expect.poll(() => fakeDb.commands.requests.map((r) => r.body)).toEqual([{ type: "RETURN_HOME", payload: {} }]);
    await userEvent.click(quick("Land"));
    await expect.element(quick("Return home")).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(quick("Go to…"));
    await expect.element(field("Latitude (deg)")).toBeInTheDocument();
  });

  it("opens Go to with map pick when another part of the page asked for it for this drone", async () => {
    // Asked before the form is there, as when the first-action card selects the drone and asks at once.
    const asked = { install: () => void (useSelectionStore().goToRequest = "d1") };
    const view = await renderComponent(CommandForm, {
      props: { droneId: "d1", linkLost: false, liveState: liveStateFaketory.build({ flight_state: "FLYING" }) },
      user: { role: "dispatcher" },
      plugins: [asked],
    });

    await expect.element(quick("Go to…")).toHaveAttribute("aria-pressed", "true");
    await expect.poll(() => useMapPickStore(view.pinia).active).toBe(true);
    expect(useSelectionStore(view.pinia).goToRequest).toBeNull();
  });

  it("keeps the other commands in More commands, and shows which one Send will send", async () => {
    await renderForm();
    expect(type().elements()).toHaveLength(0); // folded away

    await userEvent.click(more());
    await userEvent.selectOptions(type(), "SET_SPEED");

    await expect.element(send()).toHaveAccessibleName("Send Set speed");
    await expect.element(field("Speed (m/s)")).toBeInTheDocument();
  });

  it("does not list the unavailable commands until the ⓘ is pressed, then lists them with their reasons", async () => {
    await renderFor({ flight_state: "LANDED" });
    await expect.element(page.getByText("Arm the drone first")).not.toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "Unavailable commands" }));

    const list = page.getByRole("group", { name: "Unavailable now" });
    await expect.element(list).toMatchTextContent("Take off: Arm the drone first.");
    await expect.element(list).toMatchTextContent("Return home, Land: Arm and take off first.");
    await userEvent.keyboard("{Escape}");
    await expect.element(list).not.toBeInTheDocument();
  });

  it("offers the landed Go to shortcut and keeps unavailable commands in the dropdown", async () => {
    await renderFor({ flight_state: "LANDED" });
    await userEvent.click(more());

    await expect.element(page.getByRole("button", { name: "Arm, take off and go…", exact: true })).toBeEnabled();
    await expect.element(page.getByRole("option", { name: "Arm, take off and go", exact: true })).toBeEnabled();
    await expect.element(page.getByRole("option", { name: "Take off", exact: true })).toBeDisabled();
    await expect.element(page.getByRole("option", { name: "Arm", exact: true })).toBeEnabled();
    await userEvent.selectOptions(type(), "SET_SPEED");
    await expect.element(send()).toHaveAccessibleName("Send Set speed");
  });

  it("offers the next phase as a choice without changing the Send action", async () => {
    const { view } = await renderFor({ flight_state: "LANDED" });
    await expect.element(send()).toHaveAccessibleName("Send Arm");
    await view.rerender({ liveState: liveStateFaketory.build({ flight_state: "ARMED" }) });
    await expect.element(send()).toHaveAccessibleName("Send Arm");
    await expect.element(send()).toHaveAttribute("aria-disabled", "true");
    await userEvent.click(page.getByRole("button", { name: "Choose Take off" }));
    await expect.element(send()).toHaveAccessibleName("Send Take off");

    await view.rerender({ liveState: liveStateFaketory.build({ flight_state: "FLYING" }) });
    await userEvent.click(quick("Go to…"));
    await expect.element(pickButton()).toHaveAttribute("aria-pressed", "true");
    expect(fakeDb.commands.requests).toHaveLength(0);

    await view.rerender({ liveState: liveStateFaketory.build({ flight_state: "LANDED" }) });
    await expect.element(flyToButton()).toBeEnabled();
    await expect.element(field("Latitude (deg)")).toBeVisible();

    await view.rerender({ droneId: "d2", liveState: liveStateFaketory.build({ flight_state: "ARMED" }) });
    await expect.element(send()).toHaveAccessibleName("Send Take off");
  });

  it("keeps the last flying phase and permits sending when updates stop", async () => {
    const { view, connection } = await renderFor({ flight_state: "LANDED" });
    await userEvent.click(more());
    await userEvent.selectOptions(type(), "SET_SPEED");
    await userEvent.selectOptions(type(), "ARM");
    await view.rerender({ liveState: liveStateFaketory.build({ flight_state: "FLYING" }) });
    await expect.element(send()).toHaveAttribute("aria-disabled", "true");

    connection.set("reconnecting");
    await expect.element(send()).not.toHaveAttribute("aria-disabled");
    connection.set("live");
    await expect.element(send()).toHaveAttribute("aria-disabled", "true");
    await view.rerender({ droneId: "d2", liveState: liveStateFaketory.build({ flight_state: "FLYING", link: "LOST" }) });
    await expect.element(send()).toHaveAccessibleName("Send Go to");
    await expect.element(send()).not.toHaveAttribute("aria-disabled");
    await expect.element(page.getByTestId("command-link-warning")).toBeVisible();
  });

  it("names the active mission at Send Go to and redirects it through the mission endpoint", async () => {
    const mission = missionFaketory.build({ name: "Harbour run", state: "ACTIVE" });
    fakeDb.missions.add(mission);
    const { view } = await renderFor({ mission_id: mission.id, flight_state: "FLYING" });
    await useMissionsStore(view.pinia).fetchOne(mission.id);
    await field("Latitude (deg)").fill("32.08");
    await field("Longitude (deg)").fill("34.81");
    await field("Altitude (m)").fill("30");
    await expect.element(send()).toHaveAccessibleDescription("Sending Go to will end Harbour run.");

    await send().click();

    await expect.element(page.getByText("Go to sent. Waiting for the drone.")).toBeVisible();
    expect(fakeDb.missions.requests).toMatchObject([{
      id: mission.id,
      action: "abort",
      body: { action: "GOTO", target: { lat: 32.08, lon: 34.81, altitude_m: 30 } },
    }]);
    expect(fakeDb.commands.requests).toEqual([]);
  });

  it("stops Go to when the reported mission cannot be matched to this drone", async () => {
    const mission = missionFaketory.build({ drone_id: "d2", state: "ACTIVE" });
    fakeDb.missions.add(mission);
    const { view } = await renderFor({ mission_id: mission.id, flight_state: "FLYING" });
    await useMissionsStore(view.pinia).fetchOne(mission.id);

    await expect.element(send()).toHaveAttribute("aria-disabled", "true");
    await expect.element(page.getByRole("status").filter({ hasText: "Mission details are unavailable" })).toBeVisible();
  });

  it("keeps the original outcome when the phase and action change in flight", async () => {
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    worker.use(commandEndpoints.respondWith(202, { gate }));
    const { view } = await renderFor({ flight_state: "LANDED" });
    await send().click();
    await expect.poll(() => fakeDb.commands.requests.length).toBe(1);

    await view.rerender({ liveState: liveStateFaketory.build({ flight_state: "ARMED" }) });
    await userEvent.click(page.getByRole("button", { name: "Choose Take off" }));
    release();

    await expect.element(send()).toHaveAccessibleName("Send Take off");
    await expect.element(page.getByTestId("command-result")).toMatchTextContent("Arm sent. Waiting for the drone.");
  });

  it("restores a Go to draft only when returning to the aircraft that owns it", async () => {
    const { view } = await renderFor({ flight_state: "FLYING" });
    await userEvent.fill(field("Latitude (deg)"), "32.1");
    await userEvent.fill(field("Longitude (deg)"), "34.8");
    await userEvent.fill(field("Altitude (m)"), "30");
    await send().click();
    await expect.element(page.getByTestId("command-result")).toMatchTextContent("Waiting for the drone");
    fakeSocket.push("command.updated", commandFaketory.build({ id: "cmd-1", type: "GOTO", status: "ACKED" }));
    await expect.element(page.getByTestId("command-result")).toMatchTextContent("accepted Go to");
    await userEvent.fill(field("Latitude (deg)"), "32.2");

    await view.rerender({ droneId: "d2" });
    await expect.element(field("Latitude (deg)")).toHaveValue("");
    await view.rerender({ droneId: "d1" });

    await expect.element(field("Latitude (deg)")).toHaveValue("32.2");
    await expect.element(field("Longitude (deg)")).toHaveValue("34.8");
    await expect.element(pickButton()).toHaveAttribute("aria-pressed", "false");
    expect(fakeDb.commands.requests).toHaveLength(1);
  });

  it("keeps a late refusal out of another aircraft's form", async () => {
    let release = (): void => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    worker.use(commandEndpoints.respondWith(409, { gate, detail: "First aircraft refused" }));
    const { view } = await renderFor({ flight_state: "LANDED" });
    await send().click();
    await expect.poll(() => fakeDb.commands.requests.length).toBe(1);

    await view.rerender({ droneId: "d2", liveState: liveStateFaketory.build({ flight_state: "ARMED" }) });
    release();

    await expect.element(send()).toHaveAccessibleName("Send Take off");
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the result of the command just sent under Send, and follows it to the drone's answer", async () => {
    await renderComponent(CommandForm, {
      props: { droneId: "d1", linkLost: false, liveState: null },
      user: { role: "dispatcher" },
      realtime: true,
    });
    await userEvent.click(quick("Return home"));

    await userEvent.click(send());

    await expect.element(page.getByText("Return home sent. Waiting for the drone.")).toBeInTheDocument();
    const id = fakeDb.commands.forDrone("d1")[0]!.id;
    fakeSocket.push("command.updated", commandFaketory.build({ id, drone_id: "d1", type: "RETURN_HOME", status: "NACKED", nack_reason: "INVALID_STATE", nack_detail: "not flying" }));
    await expect.element(page.getByRole("alert")).toMatchTextContent("The drone refused Return home. Invalid flight state: not flying");
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderFor({ flight_state: "LANDED" });
    await userEvent.click(more());
    await userEvent.click(page.getByRole("button", { name: "Unavailable commands" }));
    await expect.element(page.getByRole("group", { name: "Unavailable now" })).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });

  it("keeps the quick actions, Send and the ⓘ inside a 340 px column", async () => {
    const { view } = await renderFor({ flight_state: "LANDED" });
    (view.container as HTMLElement).style.width = "316px";

    await expect.element(send()).toBeInTheDocument();
    for (const button of page.getByRole("button").elements()) {
      expect(button.getBoundingClientRect().right).toBeLessThanOrEqual(316 + 16);
    }
  });
});
