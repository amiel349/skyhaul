import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import type { Alert } from "../api/types";
import { alertFaketory, droneFaketory } from "../../tests/faketories";
import { fakeDb } from "../../tests/fake-db";
import { alertEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { useAlertsStore } from "../stores/alerts";
import { useFleetStore } from "../stores/fleet";
import RemoveFilteredAlerts from "./RemoveFilteredAlerts.vue";

const A1 = "00000000-0000-4000-8000-0000000000a1";
const A2 = "00000000-0000-4000-8000-0000000000a2";
const A3 = "00000000-0000-4000-8000-0000000000a3";
const acked = { acknowledged_by: "u1", acknowledged_at: "2026-01-01T00:05:00Z" };

const header = (count: number) =>
  page.getByRole("button", { name: `Remove ${count} filtered ${count === 1 ? "alert" : "alerts"}`, exact: true });
const dialog = () => page.getByRole("dialog", { name: "Remove filtered alerts?" });
const confirm = () => dialog().getByRole("button", { name: "Remove", exact: true });

/** The server holds `onServer`; the table has loaded `loaded` (all of them unless said otherwise). */
async function renderWith(onServer: Alert[], loaded: Alert[] = onServer) {
  fakeDb.alerts.add(...onServer.map((alert) => ({ ...alert })));
  const view = await renderComponent(RemoveFilteredAlerts, { user: { role: "dispatcher" } });
  const alerts = useAlertsStore(view.pinia);
  for (const alert of loaded) alerts.applyUpdate(alert);
  return { ...view, alerts };
}

const three = () => [
  alertFaketory.build({ id: A1, severity: "CRITICAL" }),
  alertFaketory.build({ id: A2, severity: "CRITICAL", ...acked }),
  alertFaketory.build({ id: A3, severity: "WARNING" }),
];

describe("RemoveFilteredAlerts", () => {
  it("labels the button with the number of filtered alerts, follows the filters and is disabled at 0", async () => {
    const { alerts } = await renderWith(three());
    await expect.element(header(3)).toBeEnabled();

    alerts.setFilter({ severity: "CRITICAL" });
    await expect.element(header(2)).toBeEnabled();
    alerts.setFilter({ severity: "INFO" });

    await expect.element(header(0)).toBeDisabled();
  });

  it("always opens a dialog with the exact count, the filters in words and the unacknowledged count", async () => {
    const { pinia, alerts } = await renderWith([
      alertFaketory.build({ id: A1, severity: "CRITICAL" }),
      alertFaketory.build({ id: A2, severity: "CRITICAL", ...acked }),
    ]);
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
    await useFleetStore(pinia).loadAll();
    alerts.setFilter({ severity: "CRITICAL", droneId: "d1" });

    await userEvent.click(header(2));

    await expect.element(dialog()).toMatchTextContent("This removes 2 alerts for everyone.");
    await expect.element(dialog()).toMatchTextContent("Filters: severity critical, drone Courier 1, open only.");
    await expect.element(dialog()).toMatchTextContent("1 of them is not acknowledged yet.");
    await expect.element(dialog().getByRole("button", { name: "Cancel" })).toHaveFocus();
    expect(fakeDb.alerts.bulkRemovals).toEqual([
      { filter: { severity: "CRITICAL", drone_id: "d1", open: true }, dry_run: true },
    ]);
  });

  it("does not claim to know the unacknowledged count when the server matches more than the table holds", async () => {
    const all = three();
    await renderWith(all, all.slice(0, 2));

    await userEvent.click(header(2));

    await expect.element(dialog()).toMatchTextContent("This removes 3 alerts");
    await expect.element(dialog()).toMatchTextContent("how many of them are not acknowledged yet is not known");
    await expect.element(dialog()).toMatchTextContent("In the table, 1 of 2 matching alerts is not acknowledged yet.");
  });

  it("on Confirm removes with the same filters and the confirmed count, and the rows leave the table", async () => {
    const { alerts } = await renderWith(three());
    alerts.setFilter({ severity: "CRITICAL" });
    await userEvent.click(header(2));
    await expect.element(confirm()).toBeEnabled();

    await userEvent.click(confirm());

    await expect.element(header(0)).toBeDisabled();
    await expect.element(dialog()).not.toBeInTheDocument();
    expect(fakeDb.alerts.bulkRemovals.at(-1)).toEqual({
      filter: { severity: "CRITICAL", open: true },
      dry_run: false,
      expected: 2,
    });
    expect(fakeDb.alerts.alerts.map((a) => a.id)).toEqual([A3]);
  });

  it("removes nothing on a 409 alerts_changed, counts again and asks again", async () => {
    await renderWith(three());
    await userEvent.click(header(3));
    await expect.element(dialog()).toMatchTextContent("This removes 3 alerts");
    fakeDb.alerts.add(alertFaketory.build({ id: "00000000-0000-4000-8000-0000000000a4" }));

    await userEvent.click(confirm());

    await expect.element(dialog().getByRole("alert")).toMatchTextContent("nothing was removed");
    await expect.element(dialog()).toMatchTextContent("This removes 4 alerts");
    expect(fakeDb.alerts.alerts).toHaveLength(4);
    await userEvent.click(confirm());
    await expect.element(dialog()).not.toBeInTheDocument();
    expect(fakeDb.alerts.bulkRemovals.at(-1)?.expected).toBe(4);
    expect(fakeDb.alerts.alerts).toHaveLength(0);
  });

  it("says when only the newest 500 will go, and afterwards that more remain", async () => {
    worker.use(alertEndpoints.previewCapped());
    await renderWith(three());
    await userEvent.click(header(3));
    await expect.element(dialog()).toMatchTextContent("Only the newest 500 are removed now; the rest remain.");
    // The fake holds 3, so a real removal of "500" is answered by this override.
    worker.use(alertEndpoints.removeCapped());

    await userEvent.click(confirm());

    await expect.element(page.getByRole("status")).toMatchTextContent("Removed 500 alerts. More alerts match");
    await expect.element(dialog()).not.toBeInTheDocument();
    await expect.element(header(3)).toBeEnabled(); // what the server still lists stays in the table
  });

  it.each([
    [403, "Not allowed"],
    [500, "Could not remove the alerts"],
  ])("keeps the rows and says why when the bulk call answers %i, and lets the user try again", async (status, message) => {
    await renderWith(three());
    await userEvent.click(header(3));
    await expect.element(confirm()).toBeEnabled();
    worker.use(...alertEndpoints.failRemovalWith(status));

    await userEvent.click(confirm());

    await expect.element(page.getByRole("alert")).toHaveTextContent(message);
    await expect.element(dialog()).not.toBeInTheDocument();
    await expect.element(header(3)).toBeEnabled();
  });
});
