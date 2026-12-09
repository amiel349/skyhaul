import { page, userEvent } from "vitest/browser";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { alertFaketory, droneFaketory } from "../../tests/faketories";
import { fake } from "../../tests/fake-socket";
import { fakeDb } from "../../tests/fake-db";
import { alertEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import type { User } from "../api/types";
import AlertsView from "./AlertsView.vue";

// The live socket is the one thing the page reaches outside itself.
vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => fake.reset());

const A1 = "00000000-0000-4000-8000-0000000000a1";
const A2 = "00000000-0000-4000-8000-0000000000a2";
const A3 = "00000000-0000-4000-8000-0000000000a3";
const acked = { acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" };

// Renders only the Alerts page (its real table, filters and dialogs) on the app's router.
const render = (role: User["role"] = "dispatcher") => renderComponent(AlertsView, { route: "/alerts", user: { role } });
const button = (name: string) => page.getByRole("button", { name, exact: true });
const checkbox = (name: string) => page.getByRole("checkbox", { name });

describe("AlertsView", () => {
  it("lists severity, code, drone, message, raised time and that nobody acknowledged it", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
    fakeDb.alerts.add(alertFaketory.build({ id: A1, drone_id: "d1", message: "Battery below 20%" }));

    await render();

    await expect.element(page.getByRole("table", { name: "Alerts" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Warning" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Courier 1" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "Battery below 20%" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "2026-01-01 00:00:00 UTC" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "No", exact: true })).toBeInTheDocument();
  });

  it("shows who acknowledged an alert and when", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, ...acked }));

    await render();

    await expect.element(page.getByRole("cell", { name: "u1 at 2026-01-01 00:05:00 UTC" })).toBeInTheDocument();
  });

  it("shows the drone's message as plain text, never as HTML", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, message: "<b>bold</b>" }));

    await render();

    await expect.element(page.getByRole("cell", { name: "<b>bold</b>" })).toBeInTheDocument();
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

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
  });

  it("filters by severity on the server and in the table", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, severity: "WARNING", code: "LOW_BATTERY" }),
      alertFaketory.build({ id: A2, severity: "CRITICAL", code: "LINK_LOST" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Severity"), "CRITICAL");

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).not.toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();
    await vi.waitFor(() => expect(fakeDb.alerts.listed.at(-1)?.get("severity")).toBe("CRITICAL"));
  });

  it("shows cleared alerts too when Show is All alerts", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1, code: "LINK_LOST", cleared_at: "2026-01-01T00:06:00Z" }));
    await render();
    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).not.toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Show"), "all");

    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();
  });

  it("filters by drone", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, drone_id: "d1", code: "LOW_BATTERY" }),
      alertFaketory.build({ id: A2, drone_id: "d2", code: "LINK_LOST" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();

    await userEvent.selectOptions(page.getByLabelText("Drone"), "d2");

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).not.toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();
  });

  it("searches the message and the code of the loaded alerts, without asking the server", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, code: "LOW_BATTERY", message: "Battery below 20%" }),
      alertFaketory.build({ id: A2, code: "LINK_LOST", message: "No heartbeat" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();
    const requests = fakeDb.alerts.listed.length;

    await userEvent.fill(page.getByLabelText("Search"), "heart");

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).not.toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();
    expect(fakeDb.alerts.listed).toHaveLength(requests);
  });

  it("sorts by severity with the most severe first", async () => {
    fakeDb.alerts.add(
      alertFaketory.build({ id: A1, severity: "INFO", code: "LINK_RESTORED" }),
      alertFaketory.build({ id: A2, severity: "CRITICAL", code: "CRITICAL_BATTERY" }),
    );
    await render();
    await expect.element(page.getByRole("cell", { name: "LINK_RESTORED" })).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "Severity" }));

    const codes = page.getByRole("cell", { name: /^(LINK_RESTORED|CRITICAL_BATTERY)$/ }).elements().map((cell) => cell.textContent?.trim());
    expect(codes).toEqual(["CRITICAL_BATTERY", "LINK_RESTORED"]);
  });

  it("acknowledges an alert from its row, and the row stays with who acknowledged it", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();

    await userEvent.click(button("Acknowledge LOW_BATTERY on d1"));

    await expect.element(page.getByRole("cell", { name: "you at 2026-01-01 00:05:00 UTC" })).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
    await expect.element(button("Acknowledge LOW_BATTERY on d1")).not.toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("asks before removing an alert, and removes it on confirm", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();

    await userEvent.click(button("Remove LOW_BATTERY on d1"));
    await expect.element(page.getByRole("dialog", { name: "Remove this alert?" })).toBeInTheDocument();
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).not.toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([A1]);
  });

  it("keeps the alert when the removal is cancelled", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();

    await userEvent.click(button("Remove LOW_BATTERY on d1"));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Cancel" }));

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
    expect(fakeDb.alerts.deleted).toEqual([]);
  });

  it("shows why a removal failed and keeps the row", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    worker.use(...alertEndpoints.failRemovalWith(403));
    await render();

    await userEvent.click(button("Remove LOW_BATTERY on d1"));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect.element(page.getByRole("alert")).toMatchTextContent("Not allowed");
    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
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
    await userEvent.click(checkbox("Select LOW_BATTERY on d1"));
    await userEvent.click(checkbox("Select LINK_LOST on d1"));

    await userEvent.click(button("Remove selected"));
    await expect.element(page.getByRole("dialog", { name: "Remove 2 alerts?" })).toBeInTheDocument();
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Remove" }));

    await expect.element(page.getByText("Removed 2 alerts.")).toBeInTheDocument();
    await expect.element(page.getByRole("cell", { name: "GEOFENCE_BREACH" })).toBeInTheDocument();
    expect(fakeDb.alerts.deleted.sort()).toEqual([A1, A2]);
  });

  it("removes nothing when the bulk confirmation is cancelled", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();
    await userEvent.click(checkbox("Select LOW_BATTERY on d1"));

    await userEvent.click(button("Remove selected"));
    await userEvent.click(page.getByRole("dialog").getByRole("button", { name: "Cancel" }));

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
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
    await expect.element(checkbox("Select LOW_BATTERY on d1")).toBeChecked();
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

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
    await expect.element(button("Acknowledge LOW_BATTERY on d1")).not.toBeInTheDocument();
    await expect.element(button("Remove LOW_BATTERY on d1")).not.toBeInTheDocument();
    await expect.element(checkbox("Select all rows on this page")).not.toBeInTheDocument();
  });

  it("adds an alert raised live, and updates and removes alerts from live events", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();
    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();

    fake.handlers?.onAlertRaised(alertFaketory.build({ id: A2, code: "LINK_LOST" }));
    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();
    fake.handlers?.onAlertUpdated(alertFaketory.build({ id: A1, ...acked }));
    await expect.element(page.getByRole("cell", { name: "u1 at 2026-01-01 00:05:00 UTC" })).toBeInTheDocument();
    fake.handlers?.onAlertRemoved({ ids: [A1] });

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).not.toBeInTheDocument();
  });

  it("does not bring back a removed alert when a late event for it arrives", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: A1 }));
    await render();
    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
    fake.handlers?.onAlertRemoved({ ids: [A1] });

    fake.handlers?.onAlertUpdated(alertFaketory.build({ id: A1 }));

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).not.toBeInTheDocument();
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

    await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();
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

    await expect.element(checkbox("Select LINK_LOST on d1")).toHaveFocus();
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

    await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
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
      await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).toBeInTheDocument();

      await userEvent.click(actions());
      await userEvent.click(page.getByRole("menuitem", { name: "Remove 2 filtered alerts" }));
      await userEvent.click(page.getByRole("dialog", { name: "Remove filtered alerts?" }).getByRole("button", { name: "Remove", exact: true }));

      await expect.element(page.getByRole("cell", { name: "LINK_LOST" })).not.toBeInTheDocument();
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

      await expect.element(page.getByRole("cell", { name: "LOW_BATTERY" })).toBeInTheDocument();
      await expect.element(actions()).not.toBeInTheDocument();
    });
  });
});
