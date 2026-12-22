import { droneFaketory, droneStateEventFaketory, liveStateFaketory, missionFaketory, sandboxFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { useFlightOutcomesStore } from "../stores/flightOutcomes";
import { useAuthStore } from "../stores/auth";
import { useFleetStore } from "../stores/fleet";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { droneEndpoints, sandboxEndpoints } from "../../tests/fake-endpoints";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import FleetList from "./FleetList.vue";

// Renders only FleetList; the fleet store is filled through the fake GET /drones.
async function renderList(...drones: ReturnType<typeof droneFaketory.build>[]) {
  fakeDb.drones.add(...drones);
  const { pinia } = await renderComponent(FleetList, { realtime: true });
  await useFleetStore(pinia).loadAll();
  return pinia;
}

// Renders FleetList for a visitor whose tab saw their run going, so an ended one is told, not welcomed.
async function renderVisitorList(current: ReturnType<typeof sandboxFaketory.build>) {
  fakeDb.sandbox.enable(current);
  const { pinia } = await renderComponent(FleetList, { user: { role: "visitor" } });
  sessionStorage.setItem(`skyhaul.sandbox.ran.${useAuthStore(pinia).user?.id}`, "1");
  await useSandboxStore(pinia).init();
  await useFleetStore(pinia).loadAll();
  return pinia;
}

// Every faketory drone is named "Drone d1" unless told otherwise; a row names its drone and carries its id for screen readers.
const row = (id: string) => page.getByRole("button", { name: new RegExp(`ID ${id}\\.`) });
const search = () => page.getByRole("searchbox", { name: "Search drones by name or id" });
const lostOnly = () => page.getByRole("button", { name: "Lost", exact: true });
const allDrones = () => page.getByRole("button", { name: "All", exact: true });

describe("FleetList", () => {
  it("shows the fleet count in the title and one calm row per drone with its name and flight state", async () => {
    await renderList(droneFaketory.build({ id: "d1", name: "Alpha" }), droneFaketory.build({ id: "d2", name: "Bravo" }));

    await expect.element(page.getByRole("heading", { name: "Fleet 2" })).toBeInTheDocument();
    await expect.element(row("d1").getByText("Alpha", { exact: true })).toBeInTheDocument();
    await expect.element(row("d1").getByText("Flying", { exact: true })).toBeInTheDocument();
    await expect.element(row("d1").getByText("80%", { exact: true })).toBeInTheDocument();
  });

  // 150 px is narrower than the panel's 200 px minimum: there "Mission completed" cannot fit, so the
  // chip must use the whole row and still not wrap, ending in an ellipsis.
  it.each([150, 200, 300])(
    "keeps the battery column beside name and status, and the outcome on one line across the row at %i px",
    async (width) => {
      fakeDb.drones.add(
        droneFaketory.build({ id: "d1", name: "Sandbox drone 3", state: liveStateFaketory.build({ battery_pct: 7 }) }),
        droneFaketory.build({ id: "d2", name: "Bravo", state: liveStateFaketory.build({ battery_pct: 100 }) }),
      );
      const { pinia, container } = await renderComponent(FleetList, { user: { role: "dispatcher" } });
      container.style.width = `${width}px`;
      await useFleetStore(pinia).loadAll();

      useFlightOutcomesStore(pinia).missionEnded(missionFaketory.build({
        state: "COMPLETED", ended_at: "2026-01-01T00:02:00Z",
      }), []);

      const outcome = row("d1").getByTestId("fleet-row-outcome-d1");
      await expect.element(outcome).toHaveTextContent("Mission completed");
      await document.fonts.ready;
      const bounds = (element: Element) => element.getBoundingClientRect();
      const chip = outcome.element() as HTMLElement;
      const critical = bounds(row("d1").getByText("CRITICAL 7%").element());
      const full = bounds(row("d2").getByText("100%").element());
      const name = bounds(row("d1").getByText("Sandbox drone 3", { exact: true }).element());
      expect(critical.right).toBe(full.right);
      // Its own line under the battery and the name, starting at the row's left edge: not in the left column.
      expect(bounds(chip).top).toBeGreaterThanOrEqual(critical.bottom);
      expect(bounds(chip).left).toBe(name.left);
      // One line, however narrow; at 300 px nothing is cut off.
      expect(bounds(chip).height).toBeLessThanOrEqual(22);
      if (width >= 300) expect(chip.scrollWidth).toBeLessThanOrEqual(chip.clientWidth);
      if (width < 200) {
        // Cut, not wrapped: wider than its box, one line, with an ellipsis.
        expect(chip.scrollWidth).toBeGreaterThan(chip.clientWidth);
        expect(getComputedStyle(chip).textOverflow).toBe("ellipsis");
        // It takes the whole row: past the left column, into the battery's.
        expect(bounds(chip).right).toBeGreaterThan(critical.left);
      }
      // The whole outcome stays in the row's accessible name, even where an ellipsis cuts it.
      await expect.element(page.getByRole("button", { name: /Mission completed/ })).toBeInTheDocument();
    },
  );

  it("shows the id only as a tooltip and to screen readers, not under the name, and no chip for a healthy link", async () => {
    await renderList(droneFaketory.build({ id: "gw0-d001", name: "Alpha" }));

    await expect.element(row("gw0-d001")).toHaveAttribute("title", "Alpha (gw0-d001)");
    // Visually hidden text, so it takes no room: the row is the two lines it was built for.
    expect(row("gw0-d001").element().getBoundingClientRect().height).toBeLessThan(52);
    await expect.element(row("gw0-d001").getByText("Link up")).not.toBeInTheDocument();
    await expect.element(row("gw0-d001").getByText("UP", { exact: true })).not.toBeInTheDocument();
  });

  it("says Waiting for telemetry in one muted line for a drone with no data: no chip, no bar", async () => {
    await renderList(droneFaketory.build({ id: "d3", state: null }));

    await expect.element(row("d3").getByText("Waiting for telemetry", { exact: true })).toBeInTheDocument();
    await expect.element(row("d3").getByText("No data")).not.toBeInTheDocument();
    await expect.element(row("d3").getByText(/%/)).not.toBeInTheDocument();
  });

  it("flags a lost link with a Link lost chip and keeps the last battery, dimmed, with its age in the tooltip", async () => {
    await renderList(
      droneFaketory.build({
        id: "d2",
        state: liveStateFaketory.build({ link: "LOST", battery_pct: 12, last_seen_at: "2026-01-01T00:00:00Z" }),
      }),
    );

    await expect.element(row("d2").getByText("Link lost", { exact: true })).toBeInTheDocument();
    await expect.element(row("d2").getByText("LOW 12%", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByTestId("fleet-row-battery-d2")).toHaveAttribute("title", expect.stringMatching(/^Last known battery, as of /));
  });

  it("keeps a low battery as a word, LOW or CRITICAL, with the number", async () => {
    await renderList(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ battery_pct: 18 }) }),
      droneFaketory.build({ id: "d2", state: liveStateFaketory.build({ battery_pct: 7 }) }),
    );

    await expect.element(row("d1").getByText("LOW 18%", { exact: true })).toBeInTheDocument();
    await expect.element(row("d2").getByText("CRITICAL 7%", { exact: true })).toBeInTheDocument();
  });

  it("updates a row live and keeps the order", async () => {
    await renderList(droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ battery_pct: 64 }) }), droneFaketory.build({ id: "d2" }));
    await expect.element(row("d1").getByText("Flying", { exact: true })).toBeInTheDocument();
    await expect.element(row("d1").getByText("64%", { exact: true })).toBeInTheDocument();

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ flight_state: "LANDING", battery_pct: 90, ts: "2026-01-01T00:00:20.000Z" }),
      }),
    );

    await expect.element(row("d1").getByText("Landing", { exact: true })).toBeInTheDocument();
    await expect.element(row("d1").getByText("90%", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByRole("listitem").nth(0)).toMatchTextContent("ID d1");
    await expect.element(page.getByRole("listitem").nth(1)).toMatchTextContent("ID d2");
  });

  it("adds a row, with its state and battery, for a drone that comes online while the page is open", async () => {
    await renderList(droneFaketory.build({ id: "d1" }));
    await expect.element(row("d1")).toBeInTheDocument();

    const state = liveStateFaketory.build({ flight_state: "LANDED", battery_pct: 64 });
    fakeDb.drones.add(droneFaketory.build({ id: "d2", state }));
    fakeSocket.push("drone.state", droneStateEventFaketory.build({ drone_id: "d2", state }));

    await expect.element(row("d2").getByText("Landed", { exact: true })).toBeInTheDocument();
    await expect.element(row("d2").getByText("64%", { exact: true })).toBeInTheDocument();
  });

  it("searches by name or id, ignoring case, and says so when nothing matches", async () => {
    await renderList(droneFaketory.build({ id: "gw0-d001", name: "Alpha" }), droneFaketory.build({ id: "gw0-d002", name: "Bravo" }));

    await userEvent.fill(search(), "ALPH");
    await expect.element(row("gw0-d001")).toBeInTheDocument();
    await expect.element(row("gw0-d002")).not.toBeInTheDocument();

    await userEvent.fill(search(), "D002");
    await expect.element(row("gw0-d002")).toBeInTheDocument();

    await userEvent.fill(search(), "zzz");
    await expect.element(page.getByRole("status")).toHaveTextContent("No drones match");
  });

  it("narrows to the lost links with the All and Lost toggle, and back", async () => {
    await renderList(
      droneFaketory.build({ id: "d1" }),
      droneFaketory.build({ id: "d2", state: liveStateFaketory.build({ link: "LOST" }) }),
    );
    await expect.element(allDrones()).toHaveAttribute("aria-pressed", "true");

    await userEvent.click(lostOnly());

    await expect.element(lostOnly()).toHaveAttribute("aria-pressed", "true");
    await expect.element(row("d2")).toBeInTheDocument();
    await expect.element(row("d1")).not.toBeInTheDocument();
    await userEvent.click(allDrones());
    await expect.element(row("d1")).toBeInTheDocument();
  });

  it("draws the search and the toggle as one clean row, with no select and no second chevron", async () => {
    await renderList(droneFaketory.build({ id: "d1" }));

    expect(page.getByRole("combobox").elements()).toHaveLength(0);
    const field = search().element().getBoundingClientRect();
    const toggle = page.getByRole("group", { name: "Link filter" }).element().getBoundingClientRect();
    expect(toggle.left).toBeGreaterThanOrEqual(field.right);
    expect(Math.abs(toggle.top + toggle.height / 2 - (field.top + field.height / 2))).toBeLessThan(2);
  });

  it("selects a drone by click and highlights its row", async () => {
    await renderList(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" }));

    await userEvent.click(row("d1"));

    await expect.element(row("d1")).toHaveAttribute("aria-pressed", "true");
    await expect.element(row("d2")).toHaveAttribute("aria-pressed", "false");
  });

  it("selects a drone with Enter and with Space from the keyboard", async () => {
    await renderList(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" }), droneFaketory.build({ id: "d3" }));
    await expect.element(row("d3")).toBeInTheDocument();
    (row("d1").element() as HTMLElement).focus();

    await userEvent.keyboard("{Tab}{Enter}");
    await expect.element(row("d2")).toHaveAttribute("aria-pressed", "true");

    await userEvent.keyboard("{Tab} ");
    await expect.element(row("d3")).toHaveAttribute("aria-pressed", "true");
    await expect.element(row("d2")).toHaveAttribute("aria-pressed", "false");
  });

  it.each(THEMES.flatMap((theme) => [200, 300].map((width) => ({ theme, width }))))(
    "keeps names and telemetry readable at $width px in the $theme theme",
    async ({ theme, width }) => {
      useTheme(theme);
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(new Date("2026-01-01T00:00:10Z"));
      const near = { lat: 32.001, lon: 34.8 };
      const target = { lat: 32.009, lon: 34.8 };
      const drones = [
        droneFaketory.build({ id: "d1", name: "Sandbox drone 1", state: liveStateFaketory.build({ target }) }),
        droneFaketory.build({ id: "d2", name: "Sandbox drone 2", state: liveStateFaketory.build({ target, battery_pct: 9, link: "LOST" }) }),
        droneFaketory.build({ id: "d3", name: "NorthTerminalLongDistanceCourier03", state: null }),
        droneFaketory.build({ id: "d4", name: "Sandbox drone 4", state: liveStateFaketory.build({ target: near }) }),
      ];
      fakeDb.drones.add(...drones);
      const { pinia, container } = await renderComponent(FleetList, { realtime: true });
      container.style.width = `${width}px`;
      await useFleetStore(pinia).loadAll();
      await expect.element(row("d1").getByText("ETA about 2 min")).toBeInTheDocument();
      await expect.element(row("d2").getByText("Link lost")).toBeInTheDocument();
      await expect.element(row("d2").getByText("CRITICAL 9%")).toBeInTheDocument();
      // No movement after 30 seconds on an 11-second trip makes the ETA a Delayed chip.
      vi.setSystemTime(new Date("2026-01-01T00:00:40Z"));
      const state = liveStateFaketory.build({ target: near, ts: new Date().toISOString() });
      fakeSocket.push("drone.state", droneStateEventFaketory.build({ drone_id: "d4", state }));
      await expect.element(row("d4").getByText("Delayed")).toBeInTheDocument();
      await document.fonts.ready;

      for (const drone of drones) {
        const button = row(drone.id);
        const name = button.getByText(drone.name, { exact: true }).element();
        expect(name.scrollWidth).toBeLessThanOrEqual(name.clientWidth);
        expect(button.element().scrollWidth).toBeLessThanOrEqual(button.element().clientWidth);
        expect(button.element().getBoundingClientRect().width).toBeLessThanOrEqual(width);
        await expect.element(button).toHaveAttribute("title", `${drone.name} (${drone.id})`);
      }
    },
  );

  it("renders a hostile drone name as text, never as HTML", async () => {
    const hostile = '<img src=x onerror="alert(1)">';
    await renderList(droneFaketory.build({ id: "d1", name: hostile }));

    await expect.element(page.getByText(hostile, { exact: true })).toBeInTheDocument();
    expect(page.getByRole("img").elements()).toHaveLength(0);
  });

  it("shows the time to the target on the row of a drone that is flying to one", async () => {
    await renderList(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ target: { lat: 32.009, lon: 34.8 } }) }),
      droneFaketory.build({ id: "d2", state: liveStateFaketory.build({ target: null }) }),
      droneFaketory.build({ id: "d3", state: liveStateFaketory.build({ flight_state: "LANDING", target: { lat: 32.009, lon: 34.8 } }) }),
    );

    await expect.element(row("d1").getByText("ETA about 2 min", { exact: true })).toBeInTheDocument();
    await expect.element(row("d2").getByText(/ETA/)).not.toBeInTheDocument();
    await expect.element(row("d3").getByText(/ETA/)).not.toBeInTheDocument();
  });

  it("says unknown on the row of a drone whose link is lost", async () => {
    await renderList(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ link: "LOST", target: { lat: 32.009, lon: 34.8 } }) }),
    );

    await expect.element(row("d1").getByText("ETA unknown", { exact: true })).toBeInTheDocument();
  });

  it("says No drones yet once an empty fleet is loaded", async () => {
    await renderList();

    await expect.element(page.getByRole("status").getByText("No drones yet")).toBeInTheDocument();
  });

  it.each([
    ["STOPPED", "idle_expired", "Simulation stopped. It ended after a while without activity."],
    ["FAILED", "heartbeat_timeout", "Simulation failed. A drone did not report in time."],
  ] as const)("says why a visitor's %s run ended, and Start again starts one", async (state, error, line) => {
    await renderVisitorList(sandboxFaketory.build({ state, error }));

    await expect.element(page.getByRole("status").getByText(line, { exact: true })).toBeVisible();
    await userEvent.click(page.getByRole("button", { name: "Start again" }));

    await expect.poll(() => fakeDb.sandbox.starts).toHaveLength(1);
    await expect.element(page.getByRole("status")).toHaveTextContent(
      "Starting your simulation. Your drones are on the way. This usually takes a few seconds.",
      { normalizeWhitespace: true },
    );
    await expect.element(page.getByRole("button", { name: "Start again" })).not.toBeInTheDocument();
  });

  it.each([
    [503, "sandbox_capacity", "The demo is busy.", "Try again"],
    [429, "sandbox_daily_limit", "Daily simulation limit reached.", null],
  ] as const)("says why a start was refused (%i %s), with its button where there is one", async (status, code, title, action) => {
    worker.use(sandboxEndpoints.startRefused(status, code));
    await renderVisitorList(sandboxFaketory.build({ state: "STOPPED" }));

    await userEvent.click(page.getByRole("button", { name: "Start again" }));

    await expect.element(page.getByRole("status").getByText(title, { exact: false })).toBeVisible();
    if (action) await expect.element(page.getByRole("button", { name: action })).toBeVisible();
    else await expect.element(page.getByRole("button", { name: /again/ })).not.toBeInTheDocument();
  });

  it("says when the visitor's simulation cannot be read, and Try again reads it again", async () => {
    worker.use(sandboxEndpoints.respondWith("get", 500));
    await renderVisitorList(sandboxFaketory.build({ state: "STOPPED" }));
    await expect.element(page.getByRole("status").getByText("No simulation. Could not reach your simulation", { exact: true }))
      .toBeVisible();
    worker.resetHandlers(...sandboxEndpoints.happyPath);

    await userEvent.click(page.getByRole("button", { name: "Try again" }));

    await expect.element(page.getByRole("status").getByText("Simulation stopped. Nothing is running.", { exact: true })).toBeVisible();
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("says nothing about the simulation before the first answer about it", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "RUNNING" }));
    const { pinia } = await renderComponent(FleetList, { user: { role: "visitor" } });
    await useFleetStore(pinia).loadAll();
    expect(useSandboxStore(pinia).screen).toBe("starting"); // what the store says until it has read the run

    await expect.element(page.getByRole("status").getByText("No drones yet")).toBeVisible();
    await expect.element(page.getByText(/Starting your simulation/)).not.toBeInTheDocument();
  });

  it("says so when the drones cannot be loaded", async () => {
    worker.use(droneEndpoints.respondWith(500));
    const { pinia } = await renderComponent(FleetList);
    await useFleetStore(pinia).loadAll();

    await expect.element(page.getByRole("alert")).toHaveTextContent("Could not load the drones");
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderList(
      droneFaketory.build({ id: "d1", name: "Alpha" }),
      droneFaketory.build({ id: "d2", state: liveStateFaketory.build({ link: "LOST", battery_pct: 12 }) }),
      droneFaketory.build({ id: "d3", state: null }),
    );
    await expect.element(row("d3")).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });
});
