import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { alertFaketory, commandFaketory, droneFaketory, liveStateFaketory } from "../../tests/faketories";
import { fakeDb } from "../../tests/fake-db";
import { alertEndpoints, commandEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { useAlertsStore } from "../stores/alerts";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useSelectionStore } from "../stores/selection";
import AlertList from "./AlertList.vue";

const A1 = "00000000-0000-4000-8000-0000000000a1";
const A2 = "00000000-0000-4000-8000-0000000000a2";
const A3 = "00000000-0000-4000-8000-0000000000a3";

const render = (role: "dispatcher" | "viewer" = "dispatcher") => renderComponent(AlertList, { user: { role } });
const rows = () => page.getByRole("listitem");
const removeButton = (code: string) => page.getByRole("button", { name: `Remove ${code} on d1` });
const dialog = () => page.getByRole("dialog", { name: "Remove this alert?" });
const acked = { acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" };

describe("AlertList", () => {
  it("loads the open alerts and lists severity, code, drone, message and raised time", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, drone_id: "d1", message: "Battery below 20%" }));

    await render();

    await expect.element(page.getByText("Warning", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByText("LOW_BATTERY", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Open drone d1" })).toBeInTheDocument();
    await expect.element(page.getByText("Battery below 20%")).toBeInTheDocument();
    await expect.element(page.getByText("2026-01-01 00:00:00 UTC")).toBeInTheDocument();
    expect(fakeDb.alerts.listed[0]?.get("open")).toBe("true");
  });

  it("shows the number of alerts in the table right beside the Alerts title", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1 }),
      alertFaketory.build({ id: A2, code: "LINK_LOST", acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" }),
    );

    await render();

    const heading = page.getByRole("heading", { name: "Alerts" });
    const count = page.getByRole("status", { name: "2 alerts, 1 unread" });
    await expect.element(count).toBeInTheDocument();
    const gap = count.element().getBoundingClientRect().left - heading.element().getBoundingClientRect().right;
    expect(gap).toBeGreaterThanOrEqual(0);
    expect(gap).toBeLessThan(40); // beside the title, not pushed over to the filters
  });

  it.each([
    ["on one row", 1100],
    ["after the row wraps", 360],
  ])("lines the bulk remove button up with the filters %s", async (_, width) => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));

    const view = await render();
    (view.container as HTMLElement).style.width = `${width}px`;

    const bulk = page.getByRole("button", { name: "Remove 1 filtered alert" });
    await expect.element(bulk).toBeInTheDocument();
    const button = bulk.element().getBoundingClientRect();
    const selects = page.getByRole("combobox").elements().map((select) => select.getBoundingClientRect());
    for (const select of selects) expect(button.height).toBe(select.height);
    // Level with the filters that share its row. On a row of its own there is nothing to compare with.
    const sameRow = selects.filter((select) => select.top < button.bottom && select.bottom > button.top);
    if (width > 1000) expect(sameRow).toHaveLength(3);
    for (const select of sameRow) expect(button.bottom).toBe(select.bottom);
  });

  it("shows the drone id for an alert whose drone is not in the fleet", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, drone_id: "ghost-9" }));

    await render();

    await expect.element(page.getByRole("button", { name: "Open drone ghost-9" })).toBeInTheDocument();
  });

  it("puts a raised alert at the top without a reload", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, message: "Old one", raised_at: "2026-01-01T00:00:00Z" }));
    const { pinia } = await render();
    await expect.element(page.getByText("Old one")).toBeInTheDocument();

    useAlertsStore(pinia).applyUpdate(
      alertFaketory.build({ id: A2, message: "Fresh one", raised_at: "2026-01-01T00:10:00Z" }),
    );

    await expect.element(rows().first()).toMatchTextContent("Fresh one");
  });

  it("changes a row in place when it is acknowledged or cleared", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }), alertFaketory.build({ id: A2, code: "LINK_LOST" }));
    const { pinia } = await render();
    await expect.element(rows().first()).toBeInTheDocument();
    const alerts = useAlertsStore(pinia);
    await userEvent.selectOptions(page.getByLabelText("Show"), "all"); // a cleared alert only shows in "all"

    alerts.applyUpdate(
      alertFaketory.build({ id: A1, acknowledged_by: "someone-else", acknowledged_at: "2026-01-01T00:05:00Z" }),
    );
    alerts.applyUpdate(alertFaketory.build({ id: A2, code: "LINK_LOST", cleared_at: "2026-01-01T00:07:00Z" }));

    await expect
      .element(page.getByText("Acknowledged by someone-else at 2026-01-01 00:05:00 UTC"))
      .toBeInTheDocument();
    await expect.element(page.getByText("Cleared at 2026-01-01 00:07:00 UTC")).toBeInTheDocument();
  });

  it("acknowledges an open alert with the button and shows who acknowledged it", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();

    await userEvent.click(page.getByRole("button", { name: /Acknowledge LOW_BATTERY/ }));

    await expect.element(page.getByText("Acknowledged by you at 2026-01-01 00:05:00 UTC")).toBeInTheDocument();
    expect(fakeDb.alerts.acked).toEqual([A1]);
    await expect.element(page.getByRole("button", { name: /Acknowledge LOW_BATTERY/ })).not.toBeInTheDocument();
  });

  it("shows the first acknowledger, with no error, when someone else got there first (409)", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    worker.use(alertEndpoints.respondWith(409, { acknowledgedBy: "dispatcher-two" }));
    await render();

    await userEvent.click(page.getByRole("button", { name: /Acknowledge LOW_BATTERY/ }));

    await expect.element(page.getByText(/Acknowledged by dispatcher-two/)).toBeInTheDocument();
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument();
  });

  it("says Not allowed when the server answers 403", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    worker.use(alertEndpoints.respondWith(403));
    await render();

    await userEvent.click(page.getByRole("button", { name: /Acknowledge LOW_BATTERY/ }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
  });

  it("shows no Acknowledge button to a viewer", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));

    await render("viewer");

    await expect.element(page.getByText("LOW_BATTERY", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: /Acknowledge/ })).not.toBeInTheDocument();
  });

  it("shows only the chosen severity", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, severity: "WARNING", message: "warn msg" }),
      alertFaketory.build({ id: A2, severity: "CRITICAL", message: "crit msg" }),
    );
    await render();
    await expect.element(page.getByText("warn msg")).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Severity"), "CRITICAL");

    await expect.element(page.getByText("crit msg")).toBeInTheDocument();
    await expect.element(page.getByText("warn msg")).not.toBeInTheDocument();
  });

  it("filters by drone and by open only versus all, using ?drone_id= and ?open=", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, drone_id: "d1", message: "on d1" }),
      alertFaketory.build({ id: A2, drone_id: "d2", message: "on d2" }),
      alertFaketory.build({ id: A3, drone_id: "d1", message: "old one", cleared_at: "2026-01-01T00:09:00Z" }),
    );
    await render();
    await expect.element(page.getByText("on d2")).toBeInTheDocument();
    await expect.element(page.getByText("old one")).not.toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Drone"), "d1");
    await expect.element(page.getByText("on d2")).not.toBeInTheDocument();
    await userEvent.selectOptions(page.getByLabelText("Show"), "all");

    await expect.element(page.getByText("old one")).toBeInTheDocument();
    const last = fakeDb.alerts.listed.at(-1);
    expect(last?.get("drone_id")).toBe("d1");
    expect(last?.has("open")).toBe(false);
  });

  it("shows CRITICAL first in its group, as a text label", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, severity: "WARNING", message: "warn msg", raised_at: "2026-01-01T00:09:00Z" }),
      alertFaketory.build({ id: A2, severity: "CRITICAL", message: "crit msg", raised_at: "2026-01-01T00:01:00Z" }),
    );

    await render();

    await expect.element(rows().first()).toMatchTextContent("Critical");
    await expect.element(rows().first()).toMatchTextContent("crit msg");
  });

  it("opens the drone in the detail panel when its name is clicked", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
    fakeDb.alerts.add(alertFaketory.build({ id: A1, drone_id: "d1" }));
    const { pinia } = await render();

    await userEvent.click(page.getByRole("button", { name: "Open drone d1" }));

    await expect.poll(() => useSelectionStore(pinia).selectedId).toBe("d1");
  });

  it("shows a message that contains HTML as plain text", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, message: "<img src=x onerror=alert(1)> <b>bold</b>" }));

    await render();

    await expect.element(page.getByText("<img src=x onerror=alert(1)> <b>bold</b>")).toBeInTheDocument();
    // No role or text query can prove an element was NOT created from the message.
    expect(document.querySelector("img[src='x']")).toBeNull();
  });

  it("asks before removing an unacknowledged alert and removes it only after Confirm", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, message: "Battery below 20%" }));
    await render();

    await userEvent.click(removeButton("LOW_BATTERY"));
    await expect.element(dialog()).toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([]);
    await userEvent.click(dialog().getByRole("button", { name: "Remove" }));

    await expect.element(page.getByText("Battery below 20%")).not.toBeInTheDocument();
    await expect.element(dialog()).not.toBeInTheDocument();
    await expect.element(page.getByRole("heading", { name: "Alerts" })).toHaveFocus();
    expect(fakeDb.alerts.deleted).toEqual([A1]);
  });

  it("removes an acknowledged alert at once, with no dialog", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, message: "Seen one", ...acked }));
    await render();

    await userEvent.click(removeButton("LOW_BATTERY"));

    await expect.element(page.getByText("Seen one")).not.toBeInTheDocument();
    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([A1]);
  });

  it("drops the rows and the count when someone else removes alerts", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, message: "Goes away" }),
      alertFaketory.build({ id: A2, message: "Stays here" }),
    );
    const { pinia } = await render();
    await expect.element(page.getByRole("status", { name: "2 alerts, 2 unread" })).toBeInTheDocument();

    // What the socket's alert.removed handler calls (the wiring is in the store test).
    useAlertsStore(pinia).applyRemoved([A1]);

    await expect.element(page.getByText("Goes away")).not.toBeInTheDocument();
    await expect.element(page.getByText("Stays here")).toBeInTheDocument();
    await expect.element(page.getByRole("status", { name: "1 alert, 1 unread" })).toBeInTheDocument();
  });

  it.each(["viewer", "signed out"] as const)("shows no Remove buttons to a %s user", async (who) => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));

    await (who === "viewer" ? render("viewer") : renderComponent(AlertList));

    await expect.element(page.getByText("LOW_BATTERY", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: /^Remove/ })).not.toBeInTheDocument();
  });

  it.each([
    [403, "Not allowed"],
    [500, "Could not remove the alert"],
  ])("keeps the row and says why when removal answers %i, and lets the user try again", async (status, message) => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, message: "Still here" }));
    worker.use(...alertEndpoints.failRemovalWith(status));
    await render();

    await userEvent.click(removeButton("LOW_BATTERY"));
    await userEvent.click(dialog().getByRole("button", { name: "Remove" }));

    await expect.element(page.getByRole("alert")).toHaveTextContent(message);
    await expect.element(dialog()).not.toBeInTheDocument();
    await expect.element(page.getByText("Still here")).toBeInTheDocument();
    await expect.element(removeButton("LOW_BATTERY")).toBeEnabled();
    await expect.element(removeButton("LOW_BATTERY")).toHaveFocus();
  });

  const goHome = (code = "LOW_BATTERY") => page.getByRole("button", { name: `Go home: d1, ${code}` });

  it("offers Go home on open battery alerts only, also on an acknowledged one", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, ...acked }),
      alertFaketory.build({ id: A2, code: "CRITICAL_BATTERY", severity: "CRITICAL" }),
      alertFaketory.build({ id: A3, code: "LINK_LOST" }),
      alertFaketory.build({ id: "00000000-0000-4000-8000-0000000000a4", cleared_at: "2026-01-01T00:09:00Z" }),
    );
    await render();
    await userEvent.selectOptions(page.getByLabelText("Show"), "all");

    await expect.element(rows().nth(3)).toBeInTheDocument();

    await expect.element(goHome()).toBeInTheDocument();
    await expect.element(goHome("CRITICAL_BATTERY")).toBeInTheDocument();
    expect(page.getByRole("button", { name: /^Go home/ }).elements()).toHaveLength(2);
  });

  it("Go home sends RETURN_HOME, follows the reply on the alert, and leaves the alert as it was", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    const { pinia } = await render();

    await userEvent.click(goHome());

    await expect.element(page.getByText("Return home sent. Waiting for the drone.")).toBeInTheDocument();
    expect(fakeDb.commands.requests.map((r) => [r.droneId, r.body])).toEqual([
      ["d1", { type: "RETURN_HOME", payload: {} }],
    ]);
    // What command.updated does.
    useCommandsStore(pinia).applyUpdate(
      commandFaketory.build({ id: "cmd-1", drone_id: "d1", type: "RETURN_HOME", status: "ACKED" }),
    );
    await expect.element(page.getByText("The drone accepted Return home.")).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: /Acknowledge LOW_BATTERY/ })).toBeInTheDocument();
    expect(fakeDb.alerts.acked).toEqual([]);
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("shows on the alert why Go home did not work", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    worker.use(commandEndpoints.respondWith(429, { retryAfter: 12 }));
    await render();

    await userEvent.click(goHome());

    await expect.element(rows().first().getByRole("alert")).toHaveTextContent(
      "Return home failed: Too many commands, wait 12 s",
    );
    await expect.element(goHome()).toBeEnabled();
  });

  it("disables Go home with the reason when the drone is certain to refuse it", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "d1", state: liveStateFaketory.build({ flight_state: "LANDED" }) }));
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    const { pinia } = await render();
    await useFleetStore(pinia).loadAll();

    useConnectionStore(pinia).set("live");

    await expect.element(goHome()).toBeDisabled();
    await expect.element(goHome()).toHaveAccessibleDescription("Go home is unavailable: Arm and take off first.");
  });

  it("shows no Go home to a viewer", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));

    await render("viewer");

    await expect.element(page.getByText("LOW_BATTERY", { exact: true })).toBeInTheDocument();
    await expect.element(goHome()).not.toBeInTheDocument();
  });

  it.each([1100, 420])("keeps the alert's buttons level and inside the row at %i px", async (width) => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    const view = await render();
    (view.container as HTMLElement).style.width = `${width}px`;

    await expect.element(goHome()).toBeInTheDocument();
    const row = rows().first().element().getBoundingClientRect();
    const buttons = ["Go home", "Acknowledge", "Remove"].map((name) =>
      rows().first().getByRole("button", { name: new RegExp(`^${name}`) }).element().getBoundingClientRect(),
    );

    for (const box of buttons) {
      expect(box.left).toBeGreaterThanOrEqual(row.left);
      expect(box.right).toBeLessThanOrEqual(row.right);
      expect(box.top).toBe(buttons[0]!.top);
    }
  });
});
