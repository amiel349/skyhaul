import { alertTitle } from "./alertView";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { alertFaketory, commandFaketory, droneFaketory, liveStateFaketory } from "../../tests/faketories";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { alertEndpoints, commandEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { useAlertsStore } from "../stores/alerts";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useSelectionStore } from "../stores/selection";
import AlertList from "./AlertList.vue";

/** An alert as the tray opens for: unacknowledged and critical. Warnings and info say so with `severity`. */
const alertOf = (over: Parameters<typeof alertFaketory.build>[0] = {}) => alertFaketory.build({ severity: "CRITICAL", ...over });
const A1 = "00000000-0000-4000-8000-0000000000a1";
const A2 = "00000000-0000-4000-8000-0000000000a2";
const A3 = "00000000-0000-4000-8000-0000000000a3";

const render = (role: "dispatcher" | "viewer" = "dispatcher") => renderComponent(AlertList, { user: { role }, realtime: true });
const rows = () => page.getByRole("listitem");
const tray = () => page.getByRole("region", { name: "Alerts" });
const toggle = () => page.getByRole("button", { name: /open|critical/ });
const menu = (code: string) => page.getByRole("button", { name: `More actions for ${alertTitle(code)} on d1` });
const dialog = () => page.getByRole("dialog", { name: "Remove this alert?" });
const acked = { acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" };

describe("AlertList", () => {
  it("folds to a single 36 px bar that says No open alerts when nothing is open", async () => {
    await render();

    await expect.element(page.getByText("No open alerts")).toBeInTheDocument();
    expect(tray().element().getBoundingClientRect().height).toBeLessThan(40);
    expect(page.getByRole("combobox").elements()).toHaveLength(0);
    expect(page.getByRole("button").elements()).toHaveLength(0);
  });

  it("says Loading alerts before the first answer, never No open alerts", async () => {
    worker.use(alertEndpoints.hangList());

    await render();

    await expect.element(page.getByText("Loading alerts…")).toBeInTheDocument();
    await expect.element(page.getByText("No open alerts")).not.toBeInTheDocument();
  });

  it("shows an error bar with Retry when the alerts cannot be read, and reads them again on Retry", async () => {
    worker.use(alertEndpoints.failListWith(500));
    await render();
    await expect.element(page.getByRole("alert")).toHaveTextContent("Could not load the alerts");
    fakeDb.alerts.add(alertOf({ id: A1 }));
    worker.resetHandlers();

    await userEvent.click(page.getByRole("button", { name: "Retry" }));

    await expect.element(page.getByText(/^1 open/)).toBeInTheDocument();
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps the alerts it has and says they may be out of date when a later read fails", async () => {
    fakeDb.alerts.add(alertOf({ id: A1 }));
    const { pinia } = await render();
    await expect.element(page.getByText(/^1 open/)).toBeInTheDocument();
    worker.use(alertEndpoints.failListWith(500));

    await useAlertsStore(pinia).refetch();

    await expect.element(page.getByRole("alert")).toHaveTextContent("The alerts may be out of date");
    await expect.element(page.getByText(/^1 open/)).toBeInTheDocument();
  });

  it("counts the open alerts and the critical ones in the bar", async () => {
    fakeDb.alerts.add(
      alertOf({ id: A1, severity: "WARNING" }),
      alertOf({ id: A2, message: "crit" }),
      alertOf({ id: A3, ...acked }),
    );

    await render();

    await expect.element(toggle()).toHaveTextContent("3 open · 2 critical");
  });

  it("counts 200+ when the server has more open alerts than the page it sent", async () => {
    worker.use(alertEndpoints.pagedList([alertOf({ id: A1 })], []));

    await render();

    await expect.element(page.getByText(/^1\+ open/)).toBeInTheDocument();
  });

  it("opens by itself while a critical alert is waiting, and folds and unfolds with the bar", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "Battery below 20%" }));
    await render();
    await expect.element(page.getByText("Battery below 20%")).toBeInTheDocument();
    await expect.element(toggle()).toHaveAttribute("aria-expanded", "true");

    await userEvent.click(toggle());
    await expect.element(page.getByText("Battery below 20%")).not.toBeInTheDocument();
    await expect.element(toggle()).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle());

    await expect.element(page.getByText("Battery below 20%")).toBeInTheDocument();
  });

  it("lists the severity, code, drone, message and how long ago for each open alert", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, drone_id: "d1", message: "Battery below 20%" }));

    await render();

    await expect.element(page.getByText("Critical", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByText("Low battery", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Open drone d1" })).toBeInTheDocument();
    await expect.element(page.getByText("Battery below 20%")).toBeInTheDocument();
    await expect.element(rows().first().getByRole("time")).toBeInTheDocument();
    expect(fakeDb.alerts.listed[0]?.get("open")).toBe("true");
  });

  it("shows the open alerts whatever the Alerts page filters say", async () => {
    fakeDb.alerts.add(
      alertOf({ id: A1, drone_id: "d1", message: "on d1" }),
      alertOf({ id: A2, drone_id: "d2", severity: "CRITICAL", message: "on d2" }),
    );
    const { pinia } = await render();
    await expect.element(page.getByText("on d2")).toBeInTheDocument();

    useAlertsStore(pinia).setFilter({ droneId: "d1", severity: "WARNING", openOnly: false });

    await expect.element(page.getByText("on d1")).toBeInTheDocument();
    await expect.element(page.getByText("on d2")).toBeInTheDocument();
  });

  it("shows the drone id for an alert whose drone is not in the fleet", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, drone_id: "ghost-9" }));

    await render();

    await expect.element(page.getByRole("button", { name: "Open drone ghost-9" })).toBeInTheDocument();
  });

  it("puts a raised alert at the top without a reload", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "Old one", raised_at: "2026-01-01T00:00:00Z" }));
    await render();
    await expect.element(page.getByText("Old one")).toBeInTheDocument();

    fakeSocket.push("alert.updated",
      alertOf({ id: A2, message: "Fresh one", raised_at: "2026-01-01T00:10:00Z" }),
    );

    await expect.element(rows().first()).toMatchTextContent("Fresh one");
  });

  it("opens itself for a new unacknowledged critical alert and announces it politely, without moving the focus", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "Old one", ...acked }));
    await render();
    await expect.element(toggle()).toHaveAttribute("aria-expanded", "false"); // everything open is acknowledged
    const button = page.getByRole("button", { name: /open/ }).element() as HTMLElement;
    button.focus();

    fakeSocket.push("alert.updated",
      alertOf({ id: A2, code: "GEOFENCE_BREACH", message: "Outside the area" }),
    );

    await expect.element(page.getByText("Outside the area")).toBeInTheDocument();
    await expect.element(page.getByText("New critical alert: Geofence breach on d1")).toBeInTheDocument();
    expect(page.getByText("New critical alert: Geofence breach on d1").element().closest("[aria-live]")?.getAttribute("aria-live")).toBe("polite");
    expect(document.activeElement).toBe(button);
  });

  it("names the warning and aircraft in the folded summary", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, severity: "WARNING", message: "Battery below 20%" }));

    const { pinia } = await render();
    useFleetStore(pinia).drones.set("d1", droneFaketory.build({ id: "d1", name: "Courier 1" }));

    await expect.element(toggle()).toHaveAccessibleName("1 open · Low battery on Courier 1");
    await expect.element(toggle()).toHaveAttribute("aria-expanded", "false");
    await expect.element(page.getByText("Battery below 20%")).not.toBeInTheDocument();
  });

  it("replaces a duplicate battery message with the measured percentage", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "battery low", value: 13 }));
    await render();

    await expect.element(page.getByText("Battery at 13%", { exact: true })).toBeVisible();
    await expect.element(page.getByText("battery low", { exact: true })).not.toBeInTheDocument();
    await userEvent.hover(page.getByTestId(`alert-code-${A1}`));
    await expect.element(page.getByRole("tooltip")).toHaveTextContent("LOW_BATTERY");
  });

  it("prioritizes a still-open critical alert over a newer unacknowledged warning", async () => {
    fakeDb.alerts.add(
      alertOf({ id: A1, code: "CRITICAL_BATTERY", severity: "CRITICAL", ...acked }),
      alertOf({ id: A2, code: "LOW_BATTERY", severity: "WARNING", drone_id: "d2" }),
    );
    await render();

    await expect.element(toggle()).toHaveAccessibleName("2 open · 1 critical · Critical battery on d1");
    await expect.element(toggle()).toHaveAttribute("aria-expanded", "false");
  });

  it("opens on the first read when an unacknowledged critical alert is already there", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, severity: "WARNING" }), alertOf({ id: A2, message: "Outside the area" }));

    await render();

    await expect.element(toggle()).toHaveAttribute("aria-expanded", "true");
    await expect.element(page.getByText("Outside the area")).toBeInTheDocument();
  });

  it("does not open for a new warning while the dispatcher has the tray folded", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "Old one" }));
    await render();
    await userEvent.click(toggle());

    fakeSocket.push("alert.updated", alertOf({ id: A2, severity: "WARNING", message: "Another warning" }));

    await expect.element(page.getByText(/^2 open/)).toBeInTheDocument();
    await expect.element(page.getByText("Another warning")).not.toBeInTheDocument();
  });

  it("dims an acknowledged alert and moves it below the unacknowledged ones, and keeps it", async () => {
    fakeDb.alerts.add(
      alertOf({ id: A1, message: "First", raised_at: "2026-01-01T00:10:00Z" }),
      alertOf({ id: A2, message: "Second", raised_at: "2026-01-01T00:01:00Z" }),
    );
    await render();
    await expect.element(rows().first()).toMatchTextContent("First");

    await userEvent.click(page.getByRole("button", { name: /Acknowledge Low battery on d1/ }).first());

    await expect.element(rows().first()).toMatchTextContent("Second");
    await expect.element(rows().nth(1)).toMatchTextContent("First");
    await expect.element(rows().nth(1)).toMatchTextContent("Acknowledged by you");
    expect(fakeDb.alerts.acked).toEqual([A1]);
  });

  it("shows Acknowledge on an unacknowledged row, and a viewer sees none of the buttons and no ⋯ menu", async () => {
    fakeDb.alerts.add(alertOf({ id: A1 }));

    await render("viewer");

    await expect.element(page.getByText("Low battery", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: /Acknowledge/ })).not.toBeInTheDocument();
    await expect.element(menu("LOW_BATTERY")).not.toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: /Go home/ })).not.toBeInTheDocument();
  });

  it("shows the first acknowledger, with no error, when someone else got there first (409)", async () => {
    fakeDb.alerts.add(alertOf({ id: A1 }));
    worker.use(alertEndpoints.respondWith(409, { acknowledgedBy: "dispatcher-two" }));
    await render();

    await userEvent.click(page.getByRole("button", { name: /Acknowledge Low battery/ }));

    await expect.element(page.getByText(/Acknowledged by another user/)).toBeInTheDocument();
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
  });

  it("says Not allowed when the server answers 403 to an acknowledge", async () => {
    fakeDb.alerts.add(alertOf({ id: A1 }));
    worker.use(alertEndpoints.respondWith(403));
    await render();

    await userEvent.click(page.getByRole("button", { name: /Acknowledge Low battery/ }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
  });

  it("puts Remove in the ⋯ menu, asks before removing an unacknowledged alert, and removes it only after Confirm", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "Battery below 20%" }));
    await render();
    expect(page.getByRole("button", { name: /^Remove/ }).elements()).toHaveLength(0);

    await userEvent.click(menu("LOW_BATTERY"));
    await userEvent.click(page.getByRole("menuitem", { name: "Remove" }));
    await expect.element(dialog()).toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([]);
    await userEvent.click(dialog().getByRole("button", { name: "Remove" }));

    await expect.element(page.getByText("Battery below 20%")).not.toBeInTheDocument();
    await expect.element(dialog()).not.toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([A1]);
    await expect.element(page.getByText("No open alerts")).toBeInTheDocument();
  });

  it("removes an acknowledged alert at once from the ⋯ menu, with no dialog", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "Seen one", ...acked }));
    await render();
    await userEvent.click(toggle());

    await userEvent.click(menu("LOW_BATTERY"));
    await userEvent.click(page.getByRole("menuitem", { name: "Remove" }));

    await expect.element(page.getByText("No open alerts")).toBeInTheDocument();
    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([A1]);
  });

  it("drops the row and the count when someone else removes an alert", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "Goes away" }), alertOf({ id: A2, message: "Stays here" }));
    await render();
    await expect.element(page.getByText(/^2 open/)).toBeInTheDocument();

    fakeSocket.push("alert.removed", { ids: [A1] });

    await expect.element(page.getByText("Goes away")).not.toBeInTheDocument();
    await expect.element(page.getByText("Stays here")).toBeInTheDocument();
    await expect.element(page.getByText(/^1 open/)).toBeInTheDocument();
  });

  it("drops the row and the count when the system clears an alert", async () => {
    const low = alertOf({ id: A1, code: "LOW_BATTERY", message: "Recovers" });
    fakeDb.alerts.add(low, alertOf({ id: A2, message: "Stays here" }));
    await render();
    await expect.element(page.getByText("Recovers")).toBeInTheDocument();
    await expect.element(page.getByText(/^2 open/)).toBeInTheDocument();

    fakeSocket.push("alert.updated", { ...low, cleared_at: "2026-01-01T00:06:00Z" });

    await expect.element(page.getByText("Recovers")).not.toBeInTheDocument();
    await expect.element(page.getByText("Stays here")).toBeInTheDocument();
    await expect.element(page.getByText(/^1 open/)).toBeInTheDocument();
  });

  it.each([
    ["GEOFENCE_BREACH", "Geofence breach"],
    ["LINK_LOST", "Link lost"],
  ] as const)("names %s in words when it is raised on the open page", async (code, title) => {
    await render();

    fakeSocket.push("alert.raised", alertOf({ id: A1, code, message: "From the drone" }));

    await expect.element(rows().first().getByText(title, { exact: true })).toBeInTheDocument();
  });

  it("keeps the row and says why when removal answers 403, and the menu works again", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "Still here", ...acked }));
    worker.use(...alertEndpoints.failRemovalWith(403));
    await render();
    await userEvent.click(toggle());

    await userEvent.click(menu("LOW_BATTERY"));
    await userEvent.click(page.getByRole("menuitem", { name: "Remove" }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
    await expect.element(page.getByText("Still here")).toBeInTheDocument();
    await expect.element(menu("LOW_BATTERY")).toBeEnabled();
  });

  it("opens the drone in the inspector when its name is clicked", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
    fakeDb.alerts.add(alertOf({ id: A1, drone_id: "d1" }));
    const { pinia } = await render();

    await userEvent.click(page.getByRole("button", { name: "Open drone d1" }));

    await expect.poll(() => useSelectionStore(pinia).selectedId).toBe("d1");
  });

  it("shows a message that contains HTML as plain text", async () => {
    fakeDb.alerts.add(alertOf({ id: A1, message: "<img src=x onerror=alert(1)> <b>bold</b>" }));

    await render();

    await expect.element(page.getByText("<img src=x onerror=alert(1)> <b>bold</b>")).toBeInTheDocument();
    // No role or text query can prove an element was NOT created from the message.
    expect(document.querySelector("img[src='x']")).toBeNull();
  });

  const goHome = (code = "LOW_BATTERY") => page.getByRole("button", { name: `Go home: d1, ${alertTitle(code)}` });

  it("offers Go home on open battery alerts only, also on an acknowledged one", async () => {
    fakeDb.alerts.add(
      alertOf({ id: A1, ...acked }),
      alertOf({ id: A2, code: "CRITICAL_BATTERY", severity: "CRITICAL" }),
      alertOf({ id: A3, code: "LINK_LOST" }),
    );
    await render();
    await expect.element(rows().nth(2)).toBeInTheDocument();

    await expect.element(goHome()).toBeInTheDocument();
    await expect.element(goHome("CRITICAL_BATTERY")).toBeInTheDocument();
    expect(page.getByRole("button", { name: /^Go home/ }).elements()).toHaveLength(2);
  });

  it("Go home sends RETURN_HOME, follows the reply on the alert, and leaves the alert as it was", async () => {
    fakeDb.alerts.add(alertOf({ id: A1 }));
    await render();

    await userEvent.click(goHome());

    await expect.element(page.getByText("Go home sent. Waiting for the drone.")).toBeInTheDocument();
    expect(fakeDb.commands.requests.map((r) => [r.droneId, r.body])).toEqual([["d1", { type: "RETURN_HOME", payload: {} }]]);
    fakeSocket.push("command.updated",
      commandFaketory.build({ id: "cmd-1", drone_id: "d1", type: "RETURN_HOME", status: "ACKED" }),
    );
    await expect.element(page.getByText("The drone accepted Go home.")).toBeInTheDocument();
    await expect.element(goHome()).toBeEnabled();
    await expect.element(page.getByRole("button", { name: /Acknowledge Low battery/ })).toBeInTheDocument();
    expect(fakeDb.alerts.acked).toEqual([]);
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("holds both battery actions pending, then permits retry after a refusal", async () => {
    fakeDb.alerts.add(alertOf({ id: A1 }), alertOf({ id: A2, code: "CRITICAL_BATTERY", severity: "CRITICAL" }));
    await render();

    await userEvent.click(goHome());
    await expect.element(page.getByText("Go home sent. Waiting for the drone.")).toBeInTheDocument();
    await expect.element(goHome()).toHaveAttribute("aria-busy", "true");
    await expect.element(goHome("CRITICAL_BATTERY")).toHaveAttribute("aria-busy", "true");
    fakeSocket.push("command.updated",
      commandFaketory.build({ id: "cmd-1", type: "RETURN_HOME", status: "NACKED", nack_reason: "INVALID_STATE" }),
    );

    await expect.element(page.getByText("The drone refused Go home. Invalid flight state")).toBeInTheDocument();
    await userEvent.click(goHome("CRITICAL_BATTERY"));
    await expect.element(page.getByText("Go home sent. Waiting for the drone.")).toBeInTheDocument();
    await expect.element(page.getByText("The drone refused Go home. Invalid flight state")).toBeInTheDocument();
    expect(fakeDb.commands.requests).toHaveLength(2);
  });

  it("explains on both battery rows that the drone is already returning", async () => {
    const state = liveStateFaketory.build({ flight_state: "RETURNING", last_seen_at: new Date().toISOString() });
    fakeDb.drones.add(droneFaketory.build({ name: "d1", state }));
    fakeDb.alerts.add(alertOf({ id: A1 }), alertOf({ id: A2, code: "CRITICAL_BATTERY", severity: "CRITICAL" }));
    const { pinia } = await render();
    await useFleetStore(pinia).loadAll();

    useConnectionStore(pinia).set("live");

    await expect.element(goHome()).toHaveAttribute("aria-disabled", "true");
    await expect.element(goHome("CRITICAL_BATTERY")).toHaveAttribute("aria-disabled", "true");
    expect(page.getByText("Go home is unavailable: Already returning home.").elements()).toHaveLength(2);
  });

  it("shows on the alert why Go home did not work", async () => {
    fakeDb.alerts.add(alertOf({ id: A1 }));
    worker.use(commandEndpoints.respondWith(429, { retryAfter: 12 }));
    await render();

    await userEvent.click(goHome());

    await expect.element(rows().first().getByRole("alert")).toHaveTextContent("Go home failed: Too many commands, wait 12 s");
    await expect.element(goHome()).toBeEnabled();
  });

  it("says inline why Go home is unavailable, and keeps the button focusable", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "d1", state: liveStateFaketory.build({ flight_state: "LANDED" }) }));
    fakeDb.alerts.add(alertOf({ id: A1 }));
    const { pinia } = await render();
    await useFleetStore(pinia).loadAll();

    useConnectionStore(pinia).set("live");

    await expect.element(page.getByText("Go home is unavailable: Arm and take off first.")).toBeInTheDocument();
    await expect.element(goHome()).toHaveAttribute("aria-disabled", "true");
    (goHome().element() as HTMLElement).focus();
    await expect.element(goHome()).toHaveFocus();
  });

  it("shows no Go home to a viewer", async () => {
    fakeDb.alerts.add(alertOf({ id: A1 }));

    await render("viewer");

    await expect.element(page.getByText("Low battery", { exact: true })).toBeInTheDocument();
    await expect.element(goHome()).not.toBeInTheDocument();
  });

  it.each([1100, 390])("keeps the alert's buttons inside the row at %i px", async (width) => {
    fakeDb.alerts.add(alertOf({ id: A1 }));
    const view = await render();
    (view.container as HTMLElement).style.width = `${width}px`;

    await expect.element(goHome()).toBeInTheDocument();
    const row = rows().first().element().getBoundingClientRect();
    for (const button of rows().first().getByRole("button").elements()) {
      const box = button.getBoundingClientRect();
      expect(box.left).toBeGreaterThanOrEqual(row.left);
      expect(box.right).toBeLessThanOrEqual(row.right + 1);
    }
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.alerts.add(
      alertOf({ id: A1 }),
      alertOf({ id: A2, severity: "CRITICAL", code: "LINK_LOST", message: "Link lost" }),
      alertOf({ id: A3, ...acked, message: "Seen" }),
    );
    await render();
    await expect.element(rows().nth(2)).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });
});
