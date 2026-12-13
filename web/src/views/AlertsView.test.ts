import { alertTitle } from "../components/alertView";
import { page, userEvent } from "vitest/browser";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { alertFaketory, commandFaketory, droneFaketory, liveStateFaketory } from "../../tests/faketories";
import { fake } from "../../tests/fake-socket";
import { fakeDb } from "../../tests/fake-db";
import { alertEndpoints, commandEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import type { User } from "../api/types";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import AlertsView from "./AlertsView.vue";

// The live socket is the one thing the page reaches outside itself.
vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => fake.reset());
afterEach(() => page.viewport(1280, 800));

const A1 = "00000000-0000-4000-8000-0000000000a1";
const A2 = "00000000-0000-4000-8000-0000000000a2";
const A3 = "00000000-0000-4000-8000-0000000000a3";
const ME = "00000000-0000-4000-8000-000000000001";
const acked = { acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" };
const ackedByMe = { acknowledged_by: ME, acknowledged_at: "2026-01-01T00:05:00Z" };
const minutesAgo = (n: number): string => new Date(Date.now() - n * 60_000).toISOString();
const menu = (code = "LOW_BATTERY") => page.getByRole("button", { name: `More actions for ${alertTitle(code)} on d1` });
const bodyRows = () => page.getByRole("row").elements().filter((row) => row.querySelector("td"));

// Renders only the Alerts page (its real table, filters and dialogs) on the app's router.
const render = (role: User["role"] = "dispatcher") => renderComponent(AlertsView, { route: "/alerts", user: { role } });
const button = (name: string) => page.getByRole("button", { name, exact: true });
const checkbox = (name: string) => page.getByRole("checkbox", { name });

describe("AlertsView", () => {
  it("lists severity, humanised alert and message, drone, how long ago and that it is open", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
    fakeDb.alerts.add(alertFaketory.build({ id: A1, drone_id: "d1", message: "Battery below 20%", raised_at: minutesAgo(2) }));

    await render();

    await expect.element(page.getByRole("table", { name: "Alerts" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Warning" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Low battery Battery below 20%" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Courier 1" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: /2 min ago/ })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Open", exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("columnheader", { name: "Acknowledged" })).not.toBeInTheDocument();
  });

  it("links a known aircraft to the map and shows an unknown aircraft as text", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }), alertFaketory.build({ id: A2, drone_id: "unknown" }));
    await render();

    await expect.element(page.getByRole("link", { name: "Courier 1" })).toHaveAttribute("href", "/drones/d1");
    await expect.element(page.getByRole("cell", { name: "unknown" })).toBeVisible();
    await expect.element(page.getByRole("link", { name: "unknown" })).not.toBeInTheDocument();
  });

  it("finds the battery percentage shown in the table and exposes the protocol code", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, message: "battery low", value: 13 }));
    await render();

    await userEvent.fill(page.getByRole("searchbox", { name: "Search" }), "13%");
    const title = page.getByTestId(`alerts-page-code-${A1}`);
    await expect.element(title).toHaveTextContent("Low battery");
    await userEvent.hover(title);
    await expect.element(page.getByRole("tooltip")).toHaveTextContent("LOW_BATTERY");
  });

  it("shows the exact time of the raise in a tooltip", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();

    const cell = page.getByTestId(`data-table-cell-raised-${A1}`);
    await expect.element(cell).toBeInTheDocument();
    await userEvent.hover(cell.getByText(/Jan/).first());

    await expect.element(page.getByRole("tooltip")).toMatchTextContent(/2026-01-01 00:00:00 UTC · local/);
  });

  it("says Acknowledged by you with how long ago for your own acknowledgement", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, acknowledged_by: ME, acknowledged_at: minutesAgo(2) }));

    await render();

    await expect.element(page.getByRole("cell", { name: /^Acknowledged by you · 2 min ago/ })).toBeInTheDocument();
  });

  it("says Acknowledged by another user, with their id in the tooltip only", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, ...acked }));
    await render();

    await expect.element(page.getByRole("cell", { name: /^Acknowledged by another user · / })).toBeInTheDocument();
    await expect.element(page.getByText("User u1", { exact: true })).not.toBeVisible();
    (page.getByText("Acknowledged by another user", { exact: true }).element() as HTMLElement).focus();

    await expect.element(page.getByText("User u1", { exact: true })).toBeVisible();
  });

  it("says Cleared for a cleared alert in the All view", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, cleared_at: "2026-01-01T00:06:00Z" }));
    await render();

    await userEvent.click(page.getByRole("button", { name: "All", exact: true }));

    await expect.element(page.getByRole("cell", { name: /^Cleared / })).toBeInTheDocument();
    expect(bodyRows().at(0)?.classList.contains("dimmed")).toBe(true);
  });

  it("dims acknowledged rows and keeps them below the unacknowledged ones, also when sorted by raised time", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, message: "Old acked", raised_at: "2026-01-01T00:01:00Z", ...ackedByMe }),
      alertFaketory.build({ id: A2, message: "New open", raised_at: "2026-01-01T00:03:00Z" }),
      alertFaketory.build({ id: A3, message: "Older open", raised_at: "2026-01-01T00:02:00Z" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: /Old acked/ })).toBeInTheDocument();
    const order = () => bodyRows().map((row) => /Old acked|New open|Older open/.exec(row.textContent ?? "")?.[0]);
    expect(order()).toEqual(["New open", "Older open", "Old acked"]);
    expect(bodyRows().at(2)?.classList.contains("dimmed")).toBe(true);
    expect(bodyRows().at(0)?.classList.contains("dimmed")).toBe(false);

    await userEvent.click(page.getByRole("button", { name: "Raised" }));
    expect(order()).toEqual(["Older open", "New open", "Old acked"]);
    await userEvent.click(page.getByRole("button", { name: "Raised" }));
    expect(order()).toEqual(["New open", "Older open", "Old acked"]);
  });

  it("moves a row below the open ones when it is acknowledged, and keeps it", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, message: "First", raised_at: "2026-01-01T00:10:00Z" }),
      alertFaketory.build({ id: A2, message: "Second", raised_at: "2026-01-01T00:01:00Z" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: /First/ })).toBeInTheDocument();

    await userEvent.click(button("Acknowledge Low battery on d1").first());

    await vi.waitFor(() => expect(bodyRows().map((r) => /First|Second/.exec(r.textContent ?? "")?.[0])).toEqual(["Second", "First"]));
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("shows the drone's message as plain text, never as HTML", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, message: "<b>bold</b>" }));

    await render();

    await expect.element(page.getByRole("cell", { name: /<b>bold<\/b>/ })).toBeInTheDocument();
  });

  it("says so when there are no alerts", async () => {
    await render();

    await expect.element(page.getByText("No alerts", { exact: true })).toBeInTheDocument();
  });

  it("shows an error with Retry when the alerts cannot be loaded, and loads them on Retry", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    worker.use(alertEndpoints.failListWith(500));
    await render();
    await expect.element(page.getByRole("alert")).toMatchTextContent("Could not load the alerts");
    worker.resetHandlers();

    await userEvent.click(button("Retry"));

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
  });

  it("filters by severity on the server and in the table", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, severity: "WARNING", code: "LOW_BATTERY" }),
      alertFaketory.build({ id: A2, severity: "CRITICAL", code: "LINK_LOST" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Severity"), "CRITICAL");

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).not.toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();
    await vi.waitFor(() => expect(fakeDb.alerts.listed.at(-1)?.get("severity")).toBe("CRITICAL"));
  });

  it("shows cleared alerts too with the All segment, asking the server for them", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, code: "LINK_LOST", cleared_at: "2026-01-01T00:06:00Z" }));
    await render();
    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).not.toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Open", exact: true })).toHaveAttribute("aria-pressed", "true");

    await userEvent.click(page.getByRole("button", { name: "All", exact: true }));

    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "All", exact: true })).toHaveAttribute("aria-pressed", "true");
    await vi.waitFor(() => expect(fakeDb.alerts.listed.at(-1)?.get("open")).toBeNull());
  });

  it("filters by drone", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, drone_id: "d1", code: "LOW_BATTERY" }),
      alertFaketory.build({ id: A2, drone_id: "d2", code: "LINK_LOST" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Drone"), "d2");

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).not.toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();
  });

  it("searches the words on the page and the raw code, without asking the server", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, code: "LOW_BATTERY", message: "Battery below 20%" }),
      alertFaketory.build({ id: A2, code: "LINK_LOST", message: "No heartbeat" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();
    const requests = fakeDb.alerts.listed.length;

    await userEvent.fill(page.getByLabelText("Search"), "low battery");

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).not.toBeInTheDocument();

    await userEvent.fill(page.getByLabelText("Search"), "link_lost");

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).not.toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();
    expect(fakeDb.alerts.listed).toHaveLength(requests);
  });

  it("sorts by severity with the most severe first", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, severity: "INFO", code: "LINK_RESTORED" }),
      alertFaketory.build({ id: A2, severity: "CRITICAL", code: "CRITICAL_BATTERY" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: /^Link restored/ })).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "Severity" }));

    const codes = page.getByRole("cell", { name: /^(Link restored|Critical battery)/ }).elements().map((cell) => /Link restored|Critical battery/.exec(cell.textContent ?? "")?.[0]);
    expect(codes).toEqual(["Critical battery", "Link restored"]);
  });

  it("acknowledges an alert from its row, and the row stays with who acknowledged it", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();

    await userEvent.click(button("Acknowledge Low battery on d1"));

    await expect.element(page.getByRole("cell", { name: /^Acknowledged by you · / })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
    await expect.element(button("Acknowledge Low battery on d1")).not.toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("moves the keyboard focus to the next open alert after acknowledging one", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, code: "LOW_BATTERY", raised_at: "2026-01-01T00:10:00Z" }),
      alertFaketory.build({ id: A2, code: "LINK_LOST", raised_at: "2026-01-01T00:01:00Z" }),
    );
    await render();
    await expect.element(button("Acknowledge Link lost on d1")).toBeInTheDocument();

    await userEvent.click(button("Acknowledge Low battery on d1"));

    await expect.element(button("Acknowledge Link lost on d1")).toHaveFocus();
  });

  it("asks before removing an alert, and removes it on confirm", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();

    await userEvent.click(menu());
    await userEvent.click(page.getByRole("menuitem", { name: "Remove" }));
    await expect.element(page.getByRole("dialog", { name: "Remove this alert?" })).toBeInTheDocument();
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).not.toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([A1]);
  });

  it("keeps the alert when the removal is cancelled", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();

    await userEvent.click(menu());
    await userEvent.click(page.getByRole("menuitem", { name: "Remove" }));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Cancel" }));

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("shows why a removal failed and keeps the row", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    worker.use(...alertEndpoints.failRemovalWith(403));
    await render();

    await userEvent.click(menu());
    await userEvent.click(page.getByRole("menuitem", { name: "Remove" }));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect.element(page.getByRole("alert")).toMatchTextContent("Not allowed");
    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
  });

  it("acknowledges the selected alerts in one action", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }), alertFaketory.build({ id: A2, code: "LINK_LOST" }));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Acknowledge selected"));

    await expect.element(page.getByText("Acknowledged 2 alerts.")).toBeInTheDocument();
    expect(fakeDb.alerts.acked.sort()).toEqual([A1, A2]);
    expect(fakeDb.alerts.find(A1)?.acknowledged_at).not.toBeNull();
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("states the count in the confirmation and removes only the selected alerts", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1 }),
      alertFaketory.build({ id: A2, code: "LINK_LOST" }),
      alertFaketory.build({ id: A3, code: "GEOFENCE_BREACH" }),
    );
    await render();
    await userEvent.click(checkbox("Select Low battery on d1"));
    await userEvent.click(checkbox("Select Link lost on d1"));

    await userEvent.click(button("Remove selected"));
    await expect.element(page.getByRole("dialog", { name: "Remove 2 alerts?" })).toBeInTheDocument();
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect.element(page.getByText("Removed 2 alerts.")).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: /^Geofence breach/ })).toBeInTheDocument();
    expect(fakeDb.alerts.deleted.sort()).toEqual([A1, A2]);
  });

  it("removes nothing when the bulk confirmation is cancelled", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();
    await userEvent.click(checkbox("Select Low battery on d1"));

    await userEvent.click(button("Remove selected"));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Cancel" }));

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("says how many removals the server refused in a bulk removal", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }), alertFaketory.build({ id: A2, code: "LINK_LOST" }));
    worker.use(...alertEndpoints.failRemovalWith(403));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Remove selected"));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect.element(page.getByText("Removed 0 of 2 alerts. Could not remove 2: Not allowed.")).toBeInTheDocument();
  });

  it("keeps the rows that failed selected after a bulk removal, and deselects the ones that went", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }), alertFaketory.build({ id: A2, code: "LINK_LOST" }));
    worker.use(alertEndpoints.failRemovalOf([A1], 403));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Remove selected"));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect.element(page.getByText("Removed 1 of 2 alerts. Could not remove 1: Not allowed.")).toBeInTheDocument();
    await expect.element(page.getByText("1 selected")).toBeInTheDocument();
    await expect.element(checkbox("Select Low battery on d1")).toBeChecked();
  });

  it("stops a bulk removal at the first 429 and says how many were not attempted and how long to wait", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1 }),
      alertFaketory.build({ id: A2, code: "LINK_LOST" }),
      alertFaketory.build({ id: A3, code: "GEOFENCE_BREACH" }),
    );
    worker.use(alertEndpoints.rateLimitRemovalsAfter(1, 12));
    await render();
    await userEvent.click(checkbox("Select all rows on this page"));

    await userEvent.click(button("Remove selected"));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect
      .element(page.getByText("Removed 1 of 3 alerts. Stopped at the rate limit: 2 not attempted. Wait 12 s."))
      .toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toHaveLength(2); // the one that went through and the one refused; the last was never sent
  });

  it("offers no acknowledge, remove or selection to a role without those permissions", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));

    await render("viewer");

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
    await expect.element(button("Acknowledge Low battery on d1")).not.toBeInTheDocument();
    await expect.element(menu()).not.toBeInTheDocument();
    await expect.element(checkbox("Select all rows on this page")).not.toBeInTheDocument();
  });

  it("adds an alert raised live, and updates and removes alerts from live events", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();
    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();

    fake.handlers?.onAlertRaised(alertFaketory.build({ id: A2, code: "LINK_LOST" }));
    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();
    fake.handlers?.onAlertUpdated(alertFaketory.build({ id: A1, ...acked }));
    await expect.element(page.getByRole("cell", { name: /^Acknowledged by another user/ })).toBeInTheDocument();
    fake.handlers?.onAlertRemoved({ ids: [A1] });

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).not.toBeInTheDocument();
  });

  it("does not bring back a removed alert when a late event for it arrives", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();
    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
    fake.handlers?.onAlertRemoved({ ids: [A1] });

    fake.handlers?.onAlertUpdated(alertFaketory.build({ id: A1 }));

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).not.toBeInTheDocument();
  });

  it("says when more alerts exist and loads the next page on request", async () => {
    worker.use(
      alertEndpoints.pagedList(
        [alertFaketory.build({ id: A1, code: "LOW_BATTERY" })],
        [alertFaketory.build({ id: A2, code: "LINK_LOST" })],
      ),
    );
    await render();
    await expect.element(page.getByText(/More alerts exist/)).toBeInTheDocument();

    await userEvent.click(button("Load more"));

    await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();
    await expect.element(page.getByText(/More alerts exist/)).not.toBeInTheDocument();
    expect(fakeDb.alerts.listed.at(-1)?.get("cursor")).toBe("page-2");
  });

  it("moves the focus to the first new row's checkbox after Load more", async () => {
    worker.use(
      alertEndpoints.pagedList(
        [alertFaketory.build({ id: A1, code: "LOW_BATTERY" })],
        [alertFaketory.build({ id: A2, code: "LINK_LOST", severity: "CRITICAL" })],
      ),
    );
    await render();

    await userEvent.click(button("Load more"));

    await expect.element(checkbox("Select Link lost on d1")).toHaveFocus();
  });

  it("shows a failed Load more without the table's error, and puts the focus back on Load more", async () => {
    worker.use(alertEndpoints.pagedListFailingMore([alertFaketory.build({ id: A1 })]));
    await render();

    await userEvent.click(button("Load more"));

    await expect.element(page.getByRole("alert")).toMatchTextContent("Could not load more alerts");
    await expect.element(page.getByText("Could not load the alerts")).not.toBeInTheDocument();
    await expect.element(button("Retry")).not.toBeInTheDocument();
    await expect.element(button("Load more")).toHaveFocus();
  });

  it("goes back to the first page when the search changes", async () => {
    fakeDb.alerts.add(
      ...Array.from({ length: 12 }, (_, i) =>
        alertFaketory.build({ id: `00000000-0000-4000-8000-00000000b${String(i).padStart(3, "0")}`, message: `Fault ${i}` }),
      ),
    );
    await render();
    await userEvent.selectOptions(page.getByLabelText("Rows per page"), "10");
    await userEvent.click(button("Next"));
    await expect.element(page.getByText("11–12 of 12", { exact: true })).toBeInTheDocument();

    await userEvent.fill(page.getByLabelText("Search"), "Fault");

    await expect.element(page.getByText("1–10 of 12", { exact: true })).toBeInTheDocument();
  });

  it("shows no more-alerts note when everything is loaded", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));

    await render();

    await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
    await expect.element(page.getByText(/More alerts exist/)).not.toBeInTheDocument();
  });

  describe("Remove filtered", () => {
    const actions = () => page.getByRole("button", { name: "Actions for the filtered alerts" });

    it("offers Remove N filtered alerts in a ⋯ menu next to the filters, and removes what the filters match", async () => {
      fakeDb.alerts.add(
        alertFaketory.build({ id: A1, drone_id: "d1" }),
        alertFaketory.build({ id: A2, drone_id: "d1", code: "LINK_LOST" }),
        alertFaketory.build({ id: A3, drone_id: "d2" }),
      );
      await render();
      await userEvent.selectOptions(page.getByLabelText("Drone"), "d1");
      await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();

      await userEvent.click(actions());
      await userEvent.click(page.getByRole("menuitem", { name: "Remove 2 filtered alerts" }));
      await userEvent.click(page.getByRole("dialog", { name: "Remove filtered alerts?" }).getByRole("button", { name: "Remove", exact: true }));

      await expect.element(page.getByRole("cell", { name: /^Link lost/ })).not.toBeInTheDocument();
      expect(fakeDb.alerts.alerts.map((a) => a.id)).toEqual([A3]);
      // Nothing matches any more: nothing to offer, and the keyboard is not left on a button that is gone.
      await expect.element(actions()).not.toBeInTheDocument();
      await expect.element(page.getByRole("heading", { name: "Alerts", level: 1 })).toHaveFocus();
    });

    it("offers nothing while no alert matches", async () => {
      await render();

      await expect.element(page.getByText("No alerts", { exact: true })).toBeInTheDocument();
      await expect.element(actions()).not.toBeInTheDocument();
    });

    it("offers nothing to a role that may not remove alerts", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }));

      await render("viewer");

      await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
      await expect.element(actions()).not.toBeInTheDocument();
    });
  });

  describe("Go home", () => {
    const goHome = (code = "LOW_BATTERY") => page.getByRole("button", { name: `Go home: d1, ${alertTitle(code)}` });

    it("is offered on open battery alerts only, also on an acknowledged one", async () => {
      fakeDb.alerts.add(
        alertFaketory.build({ id: A1, ...ackedByMe }),
        alertFaketory.build({ id: A2, code: "CRITICAL_BATTERY", severity: "CRITICAL" }),
        alertFaketory.build({ id: A3, code: "LINK_LOST" }),
      );
      await render();
      await expect.element(page.getByRole("cell", { name: /^Link lost/ })).toBeInTheDocument();

      await expect.element(goHome()).toBeInTheDocument();
      await expect.element(goHome("CRITICAL_BATTERY")).toBeInTheDocument();
      expect(page.getByRole("button", { name: /^Go home/ }).elements()).toHaveLength(2);
    });

    it("is not offered on a cleared battery alert", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1, cleared_at: "2026-01-01T00:06:00Z" }));
      await render();
      await userEvent.click(page.getByRole("button", { name: "All", exact: true }));
      await expect.element(page.getByRole("cell", { name: /^Cleared/ })).toBeInTheDocument();

      await expect.element(goHome()).not.toBeInTheDocument();
    });

    it("sends RETURN_HOME, follows the reply on the row and leaves the alert as it was", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
      const { pinia } = await render();

      await userEvent.click(goHome());

      await expect.element(page.getByText("Go home sent. Waiting for the drone.")).toBeInTheDocument();
      expect(fakeDb.commands.requests.map((r) => [r.droneId, r.body])).toEqual([["d1", { type: "RETURN_HOME", payload: {} }]]);
      useCommandsStore(pinia).applyUpdate(
        commandFaketory.build({ id: "cmd-1", drone_id: "d1", type: "RETURN_HOME", status: "ACKED" }),
      );
      await expect.element(page.getByText("The drone accepted Go home.")).toBeInTheDocument();
      await expect.element(goHome()).toBeEnabled();
      await expect.element(button("Acknowledge Low battery on d1")).toBeInTheDocument();
      expect(fakeDb.alerts.acked).toEqual([]);
      expect(fakeDb.alerts.deleted).toEqual([]);
    });

    it("holds both battery actions pending, then permits retry after a refusal", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }), alertFaketory.build({ id: A2, code: "CRITICAL_BATTERY", severity: "CRITICAL" }));
      const { pinia } = await render();

      await userEvent.click(goHome());
      await expect.element(page.getByText("Go home sent. Waiting for the drone.")).toBeInTheDocument();
      await expect.element(goHome()).toHaveAttribute("aria-busy", "true");
      await expect.element(goHome("CRITICAL_BATTERY")).toHaveAttribute("aria-busy", "true");
      useCommandsStore(pinia).applyUpdate(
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
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }), alertFaketory.build({ id: A2, code: "CRITICAL_BATTERY", severity: "CRITICAL" }));
      const { pinia } = await render();
      await useFleetStore(pinia).loadAll();

      useConnectionStore(pinia).set("live");

      await expect.element(goHome()).toHaveAttribute("aria-disabled", "true");
      await expect.element(goHome("CRITICAL_BATTERY")).toHaveAttribute("aria-disabled", "true");
      expect(page.getByText("Go home is unavailable: Already returning home.").elements()).toHaveLength(2);
    });

    it("shows on the row why Go home did not work", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
      worker.use(commandEndpoints.respondWith(429, { retryAfter: 12 }));
      await render();

      await userEvent.click(goHome());

      await expect.element(page.getByRole("alert")).toHaveTextContent("Go home failed: Too many commands, wait 12 s");
      await expect.element(goHome()).toBeEnabled();
    });

    it("says inline why Go home is unavailable and keeps the button focusable", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "d1", state: liveStateFaketory.build({ flight_state: "LANDED" }) }));
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
      const { pinia } = await render();
      await useFleetStore(pinia).loadAll();

      useConnectionStore(pinia).set("live");

      await expect.element(page.getByText("Go home is unavailable: Arm and take off first.")).toBeInTheDocument();
      await expect.element(goHome()).toHaveAttribute("aria-disabled", "true");
      (goHome().element() as HTMLElement).focus();
      await expect.element(goHome()).toHaveFocus();
    });

    it("works from the keyboard", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
      await render();
      await expect.element(goHome()).toBeInTheDocument();
      (goHome().element() as HTMLElement).focus();

      await userEvent.keyboard("{Enter}");

      await expect.element(page.getByText("Go home sent. Waiting for the drone.")).toBeInTheDocument();
    });
  });

  describe("keyboard", () => {
    it("acknowledges with Enter on the focused button", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
      await render();
      const ack = button("Acknowledge Low battery on d1");
      await expect.element(ack).toBeInTheDocument();
      (ack.element() as HTMLElement).focus();

      await userEvent.keyboard("{Enter}");

      await expect.element(page.getByRole("cell", { name: /^Acknowledged by you/ })).toBeInTheDocument();
      expect(fakeDb.alerts.acked).toEqual([A1]);
    });

    it("opens the ⋯ menu with Enter, removes with Enter on Remove after the confirmation, and Escape closes the menu", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
      await render();
      await expect.element(menu()).toBeInTheDocument();
      (menu().element() as HTMLElement).focus();

      await userEvent.keyboard("{Enter}");
      await expect.element(page.getByRole("menuitem", { name: "Remove" })).toHaveFocus();
      await userEvent.keyboard("{Escape}");
      await expect.element(page.getByRole("menuitem", { name: "Remove" })).not.toBeInTheDocument();
      await expect.element(menu()).toHaveFocus();

      await userEvent.keyboard("{Enter}");
      await userEvent.keyboard("{Enter}");
      await expect.element(page.getByRole("dialog", { name: "Remove this alert?" })).toBeInTheDocument();
      await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

      expect(fakeDb.alerts.deleted).toEqual([A1]);
    });
  });

  describe.each([
    ["admin", true],
    ["dispatcher", true],
    ["visitor", true],
    ["viewer", false],
  ] as const)("as %s", (role, operates) => {
    it(operates ? "sees Go home, Acknowledge and the ⋯ menu" : "sees the rows read-only, with no actions column", async () => {
      fakeDb.alerts.add(alertFaketory.build({ id: A1 }));

      await render(role);

      await expect.element(page.getByRole("cell", { name: /^Low battery/ })).toBeInTheDocument();
      const present = [
        page.getByRole("button", { name: "Go home: d1, Low battery" }),
        button("Acknowledge Low battery on d1"),
        menu(),
      ];
      for (const control of present) {
        if (operates) await expect.element(control).toBeInTheDocument();
        else await expect.element(control).not.toBeInTheDocument();
      }
      if (!operates) await expect.element(page.getByRole("columnheader", { name: "Actions" })).not.toBeInTheDocument();
    });
  });

  it("keeps the actions inside the row at 390 px", async () => {
    await page.viewport(390, 1100);
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();
    await expect.element(menu()).toBeInTheDocument();

    const scroll = document.querySelector(".scroll") as HTMLElement;
    const box = scroll.getBoundingClientRect();
    expect(box.right).toBeLessThanOrEqual(390);
    // The table scrolls inside its own box; the page itself does not.
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1 }),
      alertFaketory.build({ id: A2, severity: "CRITICAL", code: "LINK_LOST", message: "Link lost" }),
      alertFaketory.build({ id: A3, ...acked, message: "Seen" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: /Seen/ })).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });
});
