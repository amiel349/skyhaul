import { page, userEvent } from "vitest/browser";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { droneFaketory, logEntryFaketory, userFaketory } from "../../tests/faketories";
import { fake } from "../../tests/fake-socket";
import { fakeDb } from "../../tests/fake-db";
import { logEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { useAuthStore } from "../stores/auth";
import { useMissionsStore } from "../stores/missions";
import { missionFaketory } from "../../tests/faketories";
import LogsView from "./LogsView.vue";

// The live socket is the one thing the page reaches outside itself (it keeps the drone names).
vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => fake.reset());
afterEach(() => page.viewport(1280, 800));

const C1 = "00000000-0000-4000-8000-0000000000c1";
const C2 = "00000000-0000-4000-8000-0000000000c2";
const C3 = "00000000-0000-4000-8000-0000000000c3";
const M1 = "00000000-0000-4000-8000-0000000000b1";
const M2 = "00000000-0000-4000-8000-0000000000b2";

const command = logEntryFaketory.command;
const event = logEntryFaketory.event;

// Renders only the Logs page (its real header, tabs, tables and filters) on the app's router, as an admin.
const render = () => renderComponent(LogsView, { route: "/logs", user: { role: "admin" } });
const commandsPanel = () => page.getByRole("tabpanel", { name: "Commands" });
const eventsPanel = () => page.getByRole("tabpanel", { name: "Mission events" });
const commandsTable = () => page.getByRole("table", { name: "Commands" });
const eventsTable = () => page.getByRole("table", { name: "Mission events" });
const tab = (name: string) => page.getByRole("tab", { name });
const button = (name: string | RegExp) => page.getByRole("button", { name });
const openEvents = () => userEvent.click(tab("Mission events"));

describe("LogsView", () => {
  describe("Commands tab", () => {
    it("lists the commands newest first, with the drone's name", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
      fakeDb.logs.addCommands(
        command({ id: C1, type: "ARM", created_at: "2026-01-01T00:00:00Z" }),
        command({ id: C2, type: "LAND", created_at: "2026-01-01T00:10:00Z" }),
        command({ id: C3, type: "TAKEOFF", created_at: "2026-01-01T00:05:00Z" }),
      );

      await render();

      await expect.element(page.getByRole("row").nth(1)).toMatchTextContent("2026-01-01 00:10:00 UTC");
      await expect.element(page.getByRole("row").nth(1)).toMatchTextContent("Land");
      await expect.element(page.getByRole("row").nth(1)).toMatchTextContent("Courier 1");
      await expect.element(page.getByRole("row").nth(2)).toMatchTextContent("Take off");
      await expect.element(page.getByRole("row").nth(3)).toMatchTextContent("Arm");
    });

    it("shows the duration in milliseconds, or a dash before a reply", async () => {
      fakeDb.logs.addCommands(
        command({ id: C1, status: "ACKED", mission_id: M2, duration_ms: 120, replied_at: "2026-01-01T00:00:01Z" }),
        command({ id: C2, status: "SENT", duration_ms: null, mission_id: M1, created_at: "2025-12-31T00:00:00Z" }),
      );

      await render();

      await expect.element(commandsTable().getByRole("cell", { name: "120 ms", exact: true })).toBeInTheDocument();
      await expect.element(commandsTable().getByRole("cell", { name: "—", exact: true })).toBeInTheDocument();
    });

    it("names TIMED_OUT, NACKED and FAILED in words and marks a late reply as late", async () => {
      fakeDb.logs.addCommands(
        command({ id: C1, status: "TIMED_OUT", late: true }),
        command({ id: C2, status: "NACKED", created_at: "2025-12-31T00:00:00Z" }),
        command({ id: C3, status: "FAILED", created_at: "2025-12-30T00:00:00Z" }),
      );

      await render();

      await expect.element(commandsTable().getByText("No response", { exact: true })).toBeInTheDocument();
      await expect.element(commandsTable().getByText("Rejected", { exact: true })).toBeInTheDocument();
      await expect.element(commandsTable().getByText("Not sent", { exact: true })).toBeInTheDocument();
      await expect.element(commandsTable().getByText("Late reply", { exact: true })).toBeInTheDocument();
    });

    it("shows who requested a command: you, or the user's id", async () => {
      const other = "00000000-0000-4000-8000-000000000002";
      fakeDb.logs.addCommands(command({ id: C1 }), command({ id: C2, requested_by: other, created_at: "2025-12-31T00:00:00Z" }));

      await render();

      await expect.element(commandsTable().getByRole("cell", { name: "you", exact: true })).toBeInTheDocument();
      await expect.element(commandsTable().getByRole("cell", { name: other, exact: true })).toBeInTheDocument();
    });

    it("shows a loaded mission's title, and otherwise a short id with the full id in the tooltip", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
      fakeDb.missions.add(missionFaketory.build({ id: M1, drone_id: "d1", name: "Roof delivery" }));
      fakeDb.logs.addCommands(
        command({ id: C1, mission_id: M1, duration_ms: 5 }),
        command({ id: C2, mission_id: M2, duration_ms: 5, created_at: "2025-12-31T00:00:00Z" }),
      );

      await render();

      await expect.element(commandsTable().getByRole("cell", { name: "Roof delivery", exact: true })).toBeInTheDocument();
      const short = commandsTable().getByText(M2.slice(0, 8), { exact: true });
      await expect.element(short).toBeInTheDocument();
      await expect.element(page.getByText(M2, { exact: true })).not.toBeVisible();
      (short.element() as HTMLElement).focus();
      await expect.element(page.getByText(M2, { exact: true })).toBeVisible();
    });

    it("shows a relative time, and the exact UTC time when Exact time is on", async () => {
      fakeDb.logs.addCommands(command({ id: C1, created_at: "2026-01-01T00:10:00Z" }));
      await render();
      await expect.element(commandsTable().getByRole("time")).not.toHaveTextContent("UTC");

      await userEvent.click(page.getByRole("checkbox", { name: "Exact time" }));

      await expect.element(commandsTable().getByRole("cell", { name: "2026-01-01 00:10:00 UTC", exact: true })).toBeInTheDocument();
    });

    it("filters the loaded commands by namespace from More filters, without asking the server again", async () => {
      fakeDb.logs.addCommands(
        command({ id: C1, namespace: "default", type: "ARM" }),
        command({ id: C2, namespace: "sbx-1", type: "LAND", created_at: "2025-12-31T00:00:00Z" }),
      );
      await render();
      await expect.element(commandsTable().getByText("Land", { exact: true })).toBeInTheDocument();
      const requests = fakeDb.logs.listedCommands.length;

      await userEvent.click(commandsPanel().getByRole("button", { name: "More filters" }));
      await userEvent.selectOptions(commandsPanel().getByLabelText("Namespace"), "sbx-1");

      await expect.element(commandsTable().getByText("Arm", { exact: true })).not.toBeInTheDocument();
      await expect.element(commandsTable().getByText("Land", { exact: true })).toBeInTheDocument();
      expect(fakeDb.logs.listedCommands).toHaveLength(requests);
    });

    it("clears a namespace choice that the newly loaded rows do not contain", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }), droneFaketory.build({ id: "d2", name: "Courier 2" }));
      fakeDb.logs.addCommands(
        command({ id: C1, drone_id: "d1", namespace: "default", type: "ARM" }),
        command({ id: C2, drone_id: "d2", namespace: "sbx-1", type: "LAND", created_at: "2025-12-31T00:00:00Z" }),
      );
      await render();
      await userEvent.click(commandsPanel().getByRole("button", { name: "More filters" }));
      await userEvent.selectOptions(commandsPanel().getByLabelText("Namespace"), "sbx-1");
      await expect.element(commandsTable().getByText("Land", { exact: true })).toBeInTheDocument();

      await userEvent.selectOptions(commandsPanel().getByLabelText("Drone"), "d1");

      await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();
      await expect.element(commandsPanel().getByLabelText("Namespace")).not.toBeInTheDocument();
    });

    it("has no namespace column when every command is in one namespace", async () => {
      fakeDb.logs.addCommands(command({ id: C1, namespace: "default" }), command({ id: C2, namespace: "default" }));

      await render();

      await expect.element(commandsTable()).toBeInTheDocument();
      await expect.element(page.getByRole("columnheader", { name: "Namespace" })).not.toBeInTheDocument();
    });

    it("shows a namespace column when the commands span more than one namespace", async () => {
      fakeDb.logs.addCommands(command({ id: C1, namespace: "default" }), command({ id: C2, namespace: "sbx-1" }));

      await render();

      await expect.element(page.getByRole("columnheader", { name: "Namespace" })).toBeInTheDocument();
      await expect.element(commandsTable().getByRole("cell", { name: "sbx-1", exact: true })).toBeInTheDocument();
    });

    it("opens the details of a command: correlation id, NACK reason and detail, sent and replied times", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
      fakeDb.logs.addCommands(
        command({
          id: C1,
          status: "NACKED",
          correlation_id: "00000000-0000-4000-8000-0000000000e9",
          nack_reason: "INVALID_STATE",
          nack_detail: "<b>not armed</b>",
          sent_at: "2026-01-01T00:00:02Z",
          replied_at: "2026-01-01T00:00:03Z",
        }),
      );
      await render();
      const toggle = button(/^Details of Arm to Courier 1/);
      await expect.element(toggle).toHaveAttribute("aria-expanded", "false");

      await userEvent.click(toggle);

      await expect.element(toggle).toHaveAttribute("aria-expanded", "true");
      await expect.element(page.getByText("00000000-0000-4000-8000-0000000000e9", { exact: true })).toBeInTheDocument();
      await expect.element(page.getByText("INVALID_STATE", { exact: true })).toBeInTheDocument();
      await expect.element(page.getByText("ARM · NACKED", { exact: true })).toBeInTheDocument();
      // Drone text is shown as text, never as HTML.
      await expect.element(page.getByText("<b>not armed</b>", { exact: true })).toBeInTheDocument();
      await expect.element(page.getByText("2026-01-01 00:00:02 UTC", { exact: true })).toBeInTheDocument();
      await expect.element(page.getByText("2026-01-01 00:00:03 UTC", { exact: true })).toBeInTheDocument();
    });

    it("closes the details again", async () => {
      fakeDb.logs.addCommands(command({ id: C1, correlation_id: "00000000-0000-4000-8000-0000000000e9" }));
      await render();
      const toggle = button(/^Details of Arm/);
      await userEvent.click(toggle);

      await userEvent.click(toggle);

      await expect.element(toggle).toHaveAttribute("aria-expanded", "false");
      await expect.element(page.getByText("00000000-0000-4000-8000-0000000000e9", { exact: true })).not.toBeInTheDocument();
    });

    it("says there are no commands when the log is empty", async () => {
      await render();

      await expect.element(commandsPanel().getByText("No commands have been sent in this workspace yet")).toBeInTheDocument();
    });

    it("offers Clear filters when a command search finds no matches", async () => {
      fakeDb.logs.addCommands(command({ id: C1, type: "ARM" }));
      await render();
      await userEvent.selectOptions(commandsPanel().getByLabelText("Type"), "GOTO");

      await expect.element(page.getByText("No commands match these filters")).toBeVisible();
      await userEvent.click(button("Clear filters"));

      await expect.element(commandsPanel().getByLabelText("Type")).toHaveValue("");
      await expect.element(button("Clear filters")).not.toBeInTheDocument();
    });

    it("sends no filter at first, and asks for the newest page", async () => {
      await render();

      await expect.poll(() => fakeDb.logs.listedCommands.length).toBe(1);
      const query = fakeDb.logs.listedCommands[0]!;
      expect([...query.keys()].sort()).toEqual(["limit"]);
    });

    it("asks the server for one drone when the drone filter changes", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }), droneFaketory.build({ id: "d2", name: "Courier 2" }));
      fakeDb.logs.addCommands(
        command({ id: C1, drone_id: "d1", type: "ARM" }),
        command({ id: C2, drone_id: "d2", type: "LAND", created_at: "2025-12-31T00:00:00Z" }),
      );
      await render();
      await expect.element(commandsTable().getByText("Land", { exact: true })).toBeInTheDocument();

      await userEvent.selectOptions(commandsPanel().getByLabelText("Drone"), "d2");

      await expect.poll(() => fakeDb.logs.listedCommands.at(-1)?.get("drone_id")).toBe("d2");
      await expect.element(commandsTable().getByText("Arm", { exact: true })).not.toBeInTheDocument();
    });

    it("asks the server for one type when the type filter changes", async () => {
      await render();

      await userEvent.selectOptions(commandsPanel().getByLabelText("Type"), "GOTO");

      await expect.poll(() => fakeDb.logs.listedCommands.at(-1)?.get("type")).toBe("GOTO");
    });

    it("asks the server for one status when the status filter changes", async () => {
      await render();

      await userEvent.selectOptions(commandsPanel().getByLabelText("Status"), "TIMED_OUT");

      await expect.poll(() => fakeDb.logs.listedCommands.at(-1)?.get("status")).toBe("TIMED_OUT");
    });

    it("asks for a time range, read as UTC, from the From and To fields behind More filters", async () => {
      await render();

      await userEvent.click(commandsPanel().getByRole("button", { name: "More filters" }));
      await userEvent.fill(commandsPanel().getByLabelText("From (UTC)"), "2026-01-01T10:30");
      await userEvent.fill(commandsPanel().getByLabelText("To (UTC, before)"), "2026-01-02T11:45");

      await expect.poll(() => fakeDb.logs.listedCommands.at(-1)?.get("since")).toBe("2026-01-01T10:30:00.000Z");
      await expect.poll(() => fakeDb.logs.listedCommands.at(-1)?.get("until")).toBe("2026-01-02T11:45:00.000Z");
      await expect.element(commandsPanel().getByRole("button", { name: "More filters (2)" })).toBeInTheDocument();
    });

    it("drops the answer of an older filter that arrives after a newer one", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }), droneFaketory.build({ id: "d2", name: "Courier 2" }));
      fakeDb.logs.addCommands(
        command({ id: C1, drone_id: "d1", type: "ARM" }),
        command({ id: C2, drone_id: "d2", type: "LAND", created_at: "2025-12-31T00:00:00Z" }),
      );
      const slow = logEndpoints.slowCommandsOf("d2");
      worker.use(slow.handler);
      await render();
      await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();

      await userEvent.selectOptions(commandsPanel().getByLabelText("Drone"), "d2");
      await userEvent.selectOptions(commandsPanel().getByLabelText("Drone"), "d1");
      slow.release();
      // The late d2 answer has been sent: only now does "LAND is absent" prove that it was dropped.
      await expect.poll(slow.sent).toBe(true);
      // Let the browser deliver the sent answer and the page draw it, before looking for it.
      await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));

      await expect.element(commandsTable().getByText("Land", { exact: true })).not.toBeInTheDocument();
      await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();
    });

    it("loads the next page on Load more, with a note that more exist", async () => {
      worker.use(logEndpoints.pagedCommands([command({ id: C1, type: "ARM" })], [command({ id: C2, type: "LAND" })]));
      await render();
      await expect.element(commandsPanel().getByText(/1 commands shown, more exist\./)).toBeInTheDocument();

      await userEvent.click(button("Load more"));

      await expect.element(commandsTable().getByText("Land", { exact: true })).toBeInTheDocument();
      await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();
      await expect.element(button("Load more")).not.toBeInTheDocument();
    });

    it("tells the user when Load more fails, and keeps the rows and the button", async () => {
      worker.use(logEndpoints.pagedCommandsFailingMore([command({ id: C1, type: "ARM" })]));
      await render();

      await userEvent.click(button("Load more"));

      await expect.element(page.getByRole("alert")).toHaveTextContent("Could not load more commands");
      await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();
      await expect.element(button("Load more")).toBeInTheDocument();
    });

    it("reads the first page again on Refresh and shows what is new", async () => {
      fakeDb.logs.addCommands(command({ id: C1, type: "ARM" }));
      await render();
      await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();
      fakeDb.logs.addCommands(command({ id: C2, type: "LAND", created_at: "2026-02-01T00:00:00Z" }));

      await userEvent.click(button("Refresh"));

      await expect.element(commandsTable().getByText("Land", { exact: true })).toBeInTheDocument();
    });

    it("says Not allowed when the server answers 403", async () => {
      worker.use(...logEndpoints.failWith(403));

      await render();

      await expect.element(commandsPanel().getByRole("status")).toHaveTextContent("Not allowed to read the logs");
      await expect.element(commandsTable()).not.toBeInTheDocument();
    });

    it("offers Retry when the commands cannot be loaded", async () => {
      worker.use(...logEndpoints.failWith(500));
      await render();
      await expect.element(page.getByRole("alert")).toMatchTextContent("Could not load the commands");
      fakeDb.logs.addCommands(command({ id: C1, type: "ARM" }));
      worker.use(...logEndpoints.happyPath);

      await userEvent.click(button("Retry"));

      await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();
    });
  });

  describe("Mission events tab", () => {
    it("lists the events newest first, with the mission's name or its id, and the drone's name", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
      fakeDb.logs.addEvents(
        event({ id: 1, mission_id: M1, mission_name: "Roof delivery", kind: "created", ts: "2026-01-01T00:00:00Z" }),
        event({ id: 2, mission_id: M2, mission_name: null, kind: "state_changed", ts: "2026-01-01T00:10:00Z" }),
      );
      await render();

      await openEvents();

      await expect.element(eventsTable().getByRole("cell", { name: M2.slice(0, 8), exact: true })).toBeInTheDocument();
      await expect.element(eventsTable().getByRole("row").nth(1)).toMatchTextContent("State changed");
      await expect.element(eventsTable().getByRole("row").nth(1)).toMatchTextContent("Courier 1");
      await expect.element(eventsTable().getByRole("row").nth(2)).toMatchTextContent("Roof delivery");
      await expect.element(eventsTable().getByRole("row").nth(2).getByRole("time")).toBeInTheDocument();
    });

    it("titles an unnamed mission it holds by its drone's name and stops, in the cell and in the details label", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
      fakeDb.logs.addEvents(event({ id: 1, mission_id: M2, mission_name: null, drone_id: "d1", kind: "state_changed" }));
      const { pinia } = await render();
      useMissionsStore(pinia).applyUpdate(
        missionFaketory.build({ id: M2, drone_id: "d1", name: null, waypoints: missionFaketory.waypoints(3) }),
      );

      await openEvents();

      await expect.element(eventsTable().getByRole("cell", { name: "Courier 1 · 3 stops", exact: true })).toBeInTheDocument();
      await expect.element(button(/^Details of State changed on Courier 1 · 3 stops at /)).toBeInTheDocument();
    });

    it("shows the observed state, and preserves the original data in details", async () => {
      const data = { from: "ACTIVE", to: "COMPLETED", reason: "x".repeat(100) };
      fakeDb.logs.addEvents(event({ id: 1, kind: "state_changed", data }));
      await render();
      await openEvents();
      await expect.element(eventsTable().getByText(/^State changed: Completed · X+/)).toBeInTheDocument();

      await userEvent.click(button(/^Details of State changed/));

      await expect.element(eventsPanel().getByText(`from ACTIVE, to COMPLETED, reason ${"x".repeat(100)}`, { exact: true })).toBeInTheDocument();
    });

    it("shows the mission name and the data as plain text, never as HTML", async () => {
      fakeDb.logs.addEvents(event({ id: 1, mission_name: "<b>bold</b>", data: { note: "<i>x</i>" } }));
      await render();

      await openEvents();

      await expect.element(eventsTable().getByRole("cell", { name: "<b>bold</b>", exact: true })).toBeInTheDocument();
      await userEvent.click(button(/^Details of /));
    await expect.element(eventsTable().getByText("note <i>x</i>", { exact: true })).toBeInTheDocument();
    });

    it("has no namespace column for one namespace and shows it for several", async () => {
      fakeDb.logs.addEvents(event({ id: 1, namespace: "default" }), event({ id: 2, namespace: "sbx-1", ts: "2025-12-31T00:00:00Z" }));
      await render();

      await openEvents();

      await expect.element(eventsPanel().getByRole("columnheader", { name: "Namespace" })).toBeInTheDocument();
      await expect.element(eventsTable().getByRole("cell", { name: "sbx-1", exact: true })).toBeInTheDocument();
    });

    it("has no namespace column when every event is in one namespace", async () => {
      fakeDb.logs.addEvents(event({ id: 1, namespace: "default" }), event({ id: 2, namespace: "default" }));
      await render();

      await openEvents();

      await expect.element(eventsTable()).toBeInTheDocument();
      await expect.element(eventsPanel().getByRole("columnheader", { name: "Namespace" })).not.toBeInTheDocument();
    });

    it("is read only when the tab is first opened, and not again when it is opened a second time", async () => {
      await render();

      await openEvents();
      await userEvent.click(tab("Commands"));
      await openEvents();

      await expect.poll(() => fakeDb.logs.listedEvents.length).toBe(1);
    });

    it("asks the server for one mission when a whole mission id is pasted, and not for half of one", async () => {
      await render();
      await openEvents();
      await expect.poll(() => fakeDb.logs.listedEvents.length).toBe(1);

      await userEvent.fill(eventsPanel().getByLabelText("Mission"), "00000000-0000");
      await expect.element(eventsPanel().getByText("Not a mission id: the filter is not applied yet")).toBeInTheDocument();
      expect(fakeDb.logs.listedEvents).toHaveLength(1);
      await userEvent.fill(eventsPanel().getByLabelText("Mission"), M1);

      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("mission_id")).toBe(M1);
    });

    it("filters by a mission chosen from its title", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
      fakeDb.missions.add(missionFaketory.build({ id: M1, drone_id: "d1", name: "Roof delivery" }));
      await render();
      await openEvents();
      await expect.poll(() => fakeDb.logs.listedEvents.length).toBe(1);

      await userEvent.fill(eventsPanel().getByLabelText("Mission"), "roof");
      await userEvent.click(eventsPanel().getByRole("button", { name: "Roof delivery" }));

      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("mission_id")).toBe(M1);
    });

    it("clears an event filter when it leaves no matching mission events", async () => {
      fakeDb.logs.addEvents(event({ id: 1, mission_id: M1 }));
      await render();
      await openEvents();
      const mission = eventsPanel().getByLabelText("Mission");
      await userEvent.fill(mission, M2);

      await expect.element(eventsPanel().getByText("No mission events match these filters")).toBeVisible();
      await userEvent.click(eventsPanel().getByRole("button", { name: "Clear filters" }));

      await expect.element(mission).toHaveValue("");
      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("mission_id")).toBeNull();
      await expect.element(eventsPanel().getByRole("button", { name: "Clear filters" })).not.toBeInTheDocument();
    });

    it("drops the mission filter when the title is only partly typed, and stays valid while suggestions show", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier 1" }));
      fakeDb.missions.add(missionFaketory.build({ id: M1, drone_id: "d1", name: "Roof delivery" }));
      await render();
      await openEvents();
      await userEvent.fill(eventsPanel().getByLabelText("Mission"), "roof");
      await userEvent.click(eventsPanel().getByRole("button", { name: "Roof delivery" }));
      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("mission_id")).toBe(M1);

      await userEvent.fill(eventsPanel().getByLabelText("Mission"), "roof");

      await expect.element(eventsPanel().getByRole("button", { name: "Roof delivery" })).toBeInTheDocument();
      await expect.element(eventsPanel().getByText("Not a mission id: the filter is not applied yet")).not.toBeInTheDocument();
      await expect.element(eventsPanel().getByLabelText("Mission")).not.toHaveAttribute("aria-invalid", "true");
      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("mission_id")).toBeNull();
    });

    it("asks the server for one drone when the drone filter changes", async () => {
      fakeDb.drones.add(droneFaketory.build({ id: "d2", name: "Courier 2" }));
      await render();
      await openEvents();

      await userEvent.selectOptions(eventsPanel().getByLabelText("Drone"), "d2");

      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("drone_id")).toBe("d2");
    });

    it("asks the server for one kind when the kind filter changes", async () => {
      await render();
      await openEvents();

      await userEvent.selectOptions(eventsPanel().getByLabelText("Kind"), "renamed");

      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("kind")).toBe("renamed");
    });

    it("asks for a time range, read as UTC, from the From and To fields behind More filters", async () => {
      await render();
      await openEvents();

      await userEvent.click(eventsPanel().getByRole("button", { name: "More filters" }));
      await userEvent.fill(eventsPanel().getByLabelText("From (UTC)"), "2026-01-01T10:30");
      await userEvent.fill(eventsPanel().getByLabelText("To (UTC, before)"), "2026-01-02T11:45");

      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("since")).toBe("2026-01-01T10:30:00.000Z");
      await expect.poll(() => fakeDb.logs.listedEvents.at(-1)?.get("until")).toBe("2026-01-02T11:45:00.000Z");
    });

    it("loads the next page on Load more", async () => {
      worker.use(logEndpoints.pagedEvents([event({ id: 1, kind: "created" })], [event({ id: 2, kind: "renamed" })]));
      await render();
      await openEvents();
      await expect.element(eventsPanel().getByText(/1 events shown, more exist\./)).toBeInTheDocument();

      await userEvent.click(eventsPanel().getByRole("button", { name: "Load more" }));

      await expect.element(eventsTable().getByRole("cell", { name: "Renamed", exact: true }).first()).toBeInTheDocument();
      await expect.element(eventsTable().getByText("Created", { exact: true })).toBeInTheDocument();
    });

    it("says Not allowed when the server answers 403", async () => {
      worker.use(...logEndpoints.failWith(403));
      await render();

      await openEvents();

      await expect.element(eventsPanel().getByText("Not allowed to read the logs")).toBeInTheDocument();
    });

    it("reads the open tab again on Refresh", async () => {
      await render();
      await openEvents();
      await expect.poll(() => fakeDb.logs.listedEvents.length).toBe(1);

      await userEvent.click(button("Refresh"));

      await expect.poll(() => fakeDb.logs.listedEvents.length).toBe(2);
      expect(fakeDb.logs.listedCommands).toHaveLength(1);
    });

    it("keeps the Commands tab's filter and rows while the other tab is open", async () => {
      fakeDb.logs.addCommands(command({ id: C1, type: "ARM" }));
      await render();
      await userEvent.selectOptions(commandsPanel().getByLabelText("Type"), "ARM");
      await expect.poll(() => fakeDb.logs.listedCommands.length).toBe(2);

      await openEvents();
      await userEvent.click(tab("Commands"));

      await expect.element(commandsPanel().getByLabelText("Type")).toHaveValue("ARM");
      await expect.element(commandsTable().getByText("Arm", { exact: true }).first()).toBeInTheDocument();
      expect(fakeDb.logs.listedCommands).toHaveLength(2);
    });
  });

  describe("tabs", () => {
    it("is a tab list with the Commands tab selected, and each panel is labelled by its tab", async () => {
      await render();

      await expect.element(page.getByRole("tablist", { name: "Logs" })).toBeInTheDocument();
      await expect.element(tab("Commands")).toHaveAttribute("aria-selected", "true");
      await expect.element(tab("Mission events")).toHaveAttribute("aria-selected", "false");
      await expect.element(commandsPanel()).toBeInTheDocument();
    });

    it("moves between the tabs with the arrow keys, Home and End, and the focus follows", async () => {
      await render();
      tab("Commands").element().focus();

      await userEvent.keyboard("{ArrowRight}");
      await expect.element(tab("Mission events")).toHaveAttribute("aria-selected", "true");
      await expect.element(tab("Mission events")).toHaveFocus();
      await expect.element(eventsPanel()).toBeInTheDocument();

      await userEvent.keyboard("{ArrowRight}");
      await expect.element(tab("Commands")).toHaveFocus();

      await userEvent.keyboard("{End}");
      await expect.element(tab("Mission events")).toHaveFocus();

      await userEvent.keyboard("{Home}");
      await expect.element(tab("Commands")).toHaveFocus();

      await userEvent.keyboard("{ArrowLeft}");
      await expect.element(tab("Mission events")).toHaveAttribute("aria-selected", "true");
    });

    it("keeps only the selected tab in the tab order", async () => {
      await render();

      await expect.element(tab("Commands")).toHaveAttribute("tabindex", "0");
      await expect.element(tab("Mission events")).toHaveAttribute("tabindex", "-1");
    });
  });

  it("has the page heading, as a focus target", async () => {
    await render();

    await expect.element(page.getByRole("heading", { level: 1, name: "Logs" })).toHaveAttribute("tabindex", "-1");
  });

  it("stays on the page and says why when the signed-in role no longer reads the logs", async () => {
    const { router, pinia } = await render();
    await expect.element(commandsPanel().getByText("No commands have been sent in this workspace yet")).toBeInTheDocument();

    useAuthStore(pinia).user = userFaketory.build({ role: "dispatcher" });

    await expect.element(commandsPanel().getByText("Your account can no longer read the logs")).toBeInTheDocument();
    expect(router.currentRoute.value.name).toBe("logs");
  });

  it("says so for the Mission events tab too, and offers no Refresh", async () => {
    const { pinia } = await render();
    await openEvents();
    await expect.element(eventsPanel().getByText("Mission activity will appear here when a mission is created or its state changes")).toBeInTheDocument();

    useAuthStore(pinia).user = userFaketory.build({ role: "viewer" });

    await expect.element(eventsPanel().getByText("Your account can no longer read the logs")).toBeInTheDocument();
    await expect.element(button("Refresh")).not.toBeInTheDocument();
  });

  it("does not show rows that arrive after the role was lost", async () => {
    fakeDb.logs.addCommands(command({ id: C1, type: "ARM" }));
    const slow = logEndpoints.slowCommandsOf(null);
    worker.use(slow.handler);
    const { pinia } = await render();
    useAuthStore(pinia).user = userFaketory.build({ role: "dispatcher" });

    slow.release();
    await expect.poll(slow.sent).toBe(true);
    await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));

    await expect.element(commandsPanel().getByText("Your account can no longer read the logs")).toBeInTheDocument();
    await expect.element(commandsTable()).not.toBeInTheDocument();
  });

  it("keeps plain Not allowed for a 403 while the role still reads the logs", async () => {
    worker.use(...logEndpoints.failWith(403));

    await render();

    await expect.element(commandsPanel().getByText("Not allowed to read the logs")).toBeInTheDocument();
    await expect.element(page.getByText("Your account can no longer read the logs")).not.toBeInTheDocument();
  });

  it("keeps Load more after a refresh that fails", async () => {
    worker.use(logEndpoints.pagedCommandsThenFailing([command({ id: C1, type: "ARM" })]));
    await render();
    await expect.element(button("Load more")).toBeInTheDocument();

    await userEvent.click(button("Refresh"));

    await expect.element(page.getByRole("alert")).toMatchTextContent("Could not load the commands");
    await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();
    await expect.element(button("Load more")).toBeInTheDocument();
  });

  it("says From is after To on the Commands tab, and sends no request for it", async () => {
    await render();
    await expect.poll(() => fakeDb.logs.listedCommands.length).toBe(1);

    await userEvent.click(commandsPanel().getByRole("button", { name: "More filters" }));
    await userEvent.fill(commandsPanel().getByLabelText("To (UTC, before)"), "2026-01-01T10:00");
    await expect.poll(() => fakeDb.logs.listedCommands.length).toBe(2);
    await userEvent.fill(commandsPanel().getByLabelText("From (UTC)"), "2026-01-02T10:00");

    await expect.element(commandsPanel().getByText(/From is after To/)).toBeInTheDocument();
    expect(fakeDb.logs.listedCommands).toHaveLength(2);
  });

  it("says From is after To on the Mission events tab, and sends no request for it", async () => {
    await render();
    await openEvents();
    await expect.poll(() => fakeDb.logs.listedEvents.length).toBe(1);

    await userEvent.click(eventsPanel().getByRole("button", { name: "More filters" }));
    await userEvent.fill(eventsPanel().getByLabelText("To (UTC, before)"), "2026-01-01T10:00");
    await expect.poll(() => fakeDb.logs.listedEvents.length).toBe(2);
    await userEvent.fill(eventsPanel().getByLabelText("From (UTC)"), "2026-01-02T10:00");

    await expect.element(eventsPanel().getByText(/From is after To/)).toBeInTheDocument();
    expect(fakeDb.logs.listedEvents).toHaveLength(2);
  });

  it("explains a late reply in the details", async () => {
    fakeDb.logs.addCommands(command({ id: C1, status: "ACKED", late: true }));
    await render();

    await userEvent.click(button(/^Details of Arm/));

    await expect.element(page.getByText("The reply came after the timeout")).toBeInTheDocument();
  });

  it("keeps the filters inside the page at 390 px", async () => {
    await page.viewport(390, 800);
    fakeDb.logs.addCommands(command({ id: C1 }));
    await render();
    await expect.element(commandsPanel().getByLabelText("Drone")).toBeInTheDocument();

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.logs.addCommands(command({ id: C1, mission_id: M2, duration_ms: 5 }));
    await render();
    await expect.element(commandsTable().getByText("Arm", { exact: true })).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });
});
