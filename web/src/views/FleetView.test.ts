import L from "leaflet";
import { alertFaketory, droneFaketory, droneStateEventFaketory, liveStateFaketory, missionFaketory, sandboxFaketory, userFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import type { User } from "../api/types";
import { ROLE_PERMISSIONS } from "../auth/permissions";
import { useAuthStore } from "../stores/auth";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useSandboxStore } from "../stores/sandbox";
import { useSelectionStore } from "../stores/selection";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { fake, fakeSocket } from "../../tests/fake-socket";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { fakeDb } from "../../tests/fake-db";
import { droneEndpoints, missionEndpoints } from "../../tests/fake-endpoints";
import FleetView from "./FleetView.vue";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

beforeEach(() => fake.reset());

// Renders FleetView signed in as a dispatcher, with its real children (list, map, panel, splitters).
// It keeps the URL and the selection in step, so it runs on the app's router.
async function renderView(route = "/") {
  const view = await renderComponent(FleetView, { route, user: { role: "dispatcher" } });
  return { pinia: view.pinia, view, router: view.router };
}

async function renderViewAs(role: User["role"], route = "/") {
  return renderComponent(FleetView, { route, user: { role } });
}

const NS = sandboxFaketory.namespace(0);
const button = (name: string | RegExp) => page.getByRole("button", { name, exact: typeof name === "string" });

const ALL_ROLES = Object.keys(ROLE_PERMISSIONS) as User["role"][];
const OPERATORS: User["role"][] = ["admin", "dispatcher", "visitor"];
const SANDBOX_OWNERS: User["role"][] = ["admin", "visitor"];

/** Every control of the page that changes something, and who is shown it (issue 44). */
const CONTROLS = [
  { name: "Command form", find: () => page.getByRole("form", { name: "Send a command" }), roles: OPERATORS },
  { name: "Send", find: () => button(/^Send/), roles: OPERATORS },
  { name: "Pick on map", find: () => button("Pick on map"), roles: OPERATORS },
  { name: "Use map centre", find: () => button("Use map centre"), roles: OPERATORS },
  { name: "Cancel map pick", find: () => page.getByRole("group", { name: "Pick on map" }).getByRole("button", { name: "Cancel" }), roles: OPERATORS },
  { name: "Command log", find: () => page.getByRole("region", { name: "Command log" }), roles: OPERATORS },
  { name: "Acknowledge an alert", find: () => button(/^Acknowledge /), roles: OPERATORS },
  { name: "Alert actions (Remove)", find: () => button(/^More actions for Low battery /), roles: OPERATORS },
  { name: "Go home on a battery alert", find: () => button(/^Go home: /), roles: OPERATORS },
  { name: "Drop link", find: () => button("Drop link for 30 s"), roles: SANDBOX_OWNERS },
  { name: "Reject next command", find: () => button("Reject next command"), roles: SANDBOX_OWNERS },
  { name: "Drain battery", find: () => button("Drain battery"), roles: SANDBOX_OWNERS },
  // There are no admin screens yet, for anyone.
  { name: "Admin menu", find: () => page.getByRole("link", { name: /admin|users|audit/i }), roles: [] },
];

/** The buttons that only change what this user sees (and what GOTO needs: Pick on map is above). */
const VIEW_ONLY_BUTTONS = [
  /^Drone$/,
  /^Missions$/,
  /^(\d+\+? open|No open alerts|Loading alerts)/,
  /^Layers\./,
  /^More commands$/,
  /^Return home$/,
  /^Land$/,
  /^Go to/,
  /^Unavailable commands$/,
  /^Follow/,
  /^Details$/,
  /^Break something/,
  /^All$/,
  /^Lost$/,
  /^TAKEOFF /,
  /^ARM /,
  /^LAND /,
  /^Open drone /,
  /^(?!Go home).*Drone one/,
  /^Zoom (in|out)$/,
];

const nameOf = (element: Element) => (element.getAttribute("aria-label") ?? element.textContent ?? "").trim();

const bar = (name: string) => page.getByRole("separator", { name });
const focus = (name: string) => (bar(name).element() as HTMLElement).focus();

describe("FleetView", () => {
  it("loads the drones and opens the live socket on mount, and closes it on leaving", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" }));
    const { pinia, view } = await renderView();

    await expect.poll(() => useFleetStore(pinia).list.length).toBe(2);
    expect(fake.open).toBe(true);

    await view.unmount();
    expect(fake.open).toBe(false);
  });

  it("puts the selected drone in the URL", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1" }));
    const { pinia, router } = await renderView();
    await expect.poll(() => useFleetStore(pinia).list.length).toBe(1);

    useSelectionStore(pinia).select("d1");

    await expect.poll(() => router.currentRoute.value.fullPath).toBe("/drones/d1");
  });

  it("selects the drone named in the URL, loading it by id when the list does not have it yet", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    const { pinia } = await renderView("/drones/d1");

    await expect.poll(() => useSelectionStore(pinia).selectedId).toBe("d1");
    expect(useFleetStore(pinia).drones.get("d1")?.name).toBe("Alpha");
  });

  it("centres the map once on a drone picked in the fleet list, with the keyboard too", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier", state: liveStateFaketory.build({ position: { lat: 32.04, lon: 34.83, altitude_m: 20, heading_deg: 0, ground_speed_mps: 5 } }) }));
    const { pinia, router } = await renderView();
    const row = page.getByRole("button", { name: /ID d1\./ });
    await expect.element(row).toBeInTheDocument();
    const pan = vi.spyOn(L.Map.prototype, "panTo");
    pan.mockClear();

    (row.element() as HTMLElement).focus();
    await userEvent.keyboard("{Enter}");

    await expect.poll(() => router.currentRoute.value.fullPath).toBe("/drones/d1");
    expect(pan).toHaveBeenCalledTimes(1);
    expect(pan).toHaveBeenCalledWith([32.04, 34.83], expect.anything());
    expect(useSelectionStore(pinia).follow).toBe(false);
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });

  it("flags an id in the URL that the API does not know", async () => {
    const { pinia, router } = await renderView("/drones/nope");

    await expect.poll(() => useSelectionStore(pinia).notFoundId).toBe("nope");
    expect(router.currentRoute.value.fullPath).toBe("/drones/nope");
  });

  it("says so when there are no drones, and shows the empty alerts placeholder", async () => {
    await renderView();

    await expect.element(page.getByTestId("fleet-empty")).toBeInTheDocument();
    await expect.element(page.getByTestId("alerts-summary")).toHaveTextContent("No open alerts");
  });

  it("summarises the open alerts in the tray, which opens for an unacknowledged critical one", async () => {
    fakeDb.alerts.add(alertFaketory.build({ id: "00000000-0000-4000-8000-0000000000a1", severity: "CRITICAL" }));
    await renderView();

    await expect.element(page.getByTestId("alerts-summary")).toHaveTextContent("1 open · 1 critical");
    await expect.element(page.getByTestId("alerts-toggle")).toHaveAttribute("aria-expanded", "true");
  });

  it("keeps the map the largest part of a 1440 px page, and stacks map, list and side panel at 390 px", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier" }));
    await renderView();
    const map = () => page.getByRole("region", { name: "Fleet map" }).element().getBoundingClientRect();
    const list = () => page.getByRole("heading", { name: /^Fleet \d+$/ }).element().getBoundingClientRect();
    await expect.element(page.getByRole("heading", { name: /^Fleet \d+$/ })).toBeInTheDocument();
    // jsdom-free: the viewport is the browser's; the layout is read from the boxes.
    if (window.innerWidth >= 1100) {
      expect(map().width).toBeGreaterThan(list().width);
      expect(list().left).toBeLessThan(map().left);
    }

    await page.viewport(390, 800);
    await expect.poll(() => map().width).toBeLessThanOrEqual(390);
    expect(list().top).toBeGreaterThanOrEqual(map().bottom - 1); // stacked: the list is under the map
    await page.viewport(1440, 900);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier" }));
    fakeDb.alerts.add(alertFaketory.build({ id: "00000000-0000-4000-8000-0000000000a1", drone_id: "d1", severity: "CRITICAL" }));
    await renderView("/drones/d1");
    await expect.element(page.getByTestId("alert-row-00000000-0000-4000-8000-0000000000a1")).toBeInTheDocument();
    await expect.element(page.getByRole("form", { name: "Send a command" })).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });

  it("says so when the drones cannot be loaded", async () => {
    worker.use(droneEndpoints.respondWith(500));
    await renderView();

    await expect.element(page.getByTestId("fleet-error")).toHaveTextContent("Could not load the drones");
  });

  it("keeps the destination on the map when a sent Go to is accepted and observed", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ flight_state: "FLYING" }) }));
    await renderView("/drones/d1");
    const map = page.getByRole("region", { name: "Fleet map" });
    const form = page.getByRole("form", { name: "Send a command" });
    await userEvent.fill(form.getByRole("textbox", { name: "Latitude (deg)" }), "32.03");
    await userEvent.fill(form.getByRole("textbox", { name: "Longitude (deg)" }), "34.81");
    await userEvent.fill(form.getByRole("textbox", { name: "Altitude (m)" }), "30");
    await expect.element(map.getByRole("button", { name: /^Go to · Drone d1(?:,|$)/ })).toHaveAttribute("data-testid", "map-target-label");
    await userEvent.click(form.getByRole("button", { name: "Send Go to" }));
    await expect.element(form.getByText("Go to sent. Waiting for the drone.")).toBeVisible();

    const sent = fakeDb.commands.forDrone("d1")[0]!;
    fakeSocket.push("command.updated", { ...sent, status: "ACKED" });
    fakeSocket.push("drone.state", droneStateEventFaketory.build({
      drone_id: "d1",
      state: liveStateFaketory.build({ ts: new Date().toISOString(), flight_state: "FLYING", target: { lat: 32.03, lon: 34.81 } }),
    }));

    await expect.element(map.getByRole("button", { name: /^Go to · Drone d1(?:,|$)/ })).toHaveAttribute("data-testid", "map-active-goto");
    await expect.element(map.getByTestId("map-target-label")).not.toBeInTheDocument();
  });

  it.each(THEMES.flatMap((theme) => [390, 1100, 1440].map((width) => ({ theme, width }))))(
    "shows the landed flight’s live command rows and destination at $width px in the $theme theme",
    async ({ theme, width }) => {
      fakeDb.drones.add(droneFaketory.build({
        id: "d1",
        state: liveStateFaketory.build({ flight_state: "LANDED", position: null, armed: false }),
      }));
      onTestFinished(() => page.viewport(1280, 800));
      await page.viewport(width, 800);
      useTheme(theme);
      await renderView("/drones/d1");
      const map = page.getByRole("region", { name: "Fleet map" });
      const form = page.getByRole("form", { name: "Send a command" });
      const log = page.getByRole("region", { name: "Command log" });

      (await form.getByRole("button", { name: "Arm, take off and go…", exact: true }).findElement()).focus();
      await userEvent.keyboard("{Enter}");
      (await button("Use map centre").findElement()).focus();
      await userEvent.keyboard("{Enter}");
      await form.getByRole("textbox", { name: "Altitude (m)" }).fill("30");
      const label = map.getByRole("button", { name: /^Go to · Drone d1(?:,|$)/ });
      await expect.element(label).toHaveAttribute("data-testid", "map-target-label");
      const target = {
        lat: Number(label.element().getAttribute("data-lat")),
        lon: Number(label.element().getAttribute("data-lon")),
      };
      form.getByRole("button", { name: "Arm, take off and go", exact: true }).element().focus();
      await userEvent.keyboard("{Enter}");

      await expect.poll(() => log.getByText("Sent", { exact: true }).elements()).toHaveLength(3);
      expect(fakeDb.commands.flyToRequests).toEqual([{ droneId: "d1", body: { ...target, altitude_m: 30 } }]);
      for (const command of fakeDb.commands.forDrone("d1")) {
        fakeSocket.push("command.updated", { ...command, status: "ACKED" });
      }
      fakeSocket.push("drone.state", droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ ts: new Date().toISOString(), flight_state: "FLYING", target }),
      }));

      await expect.poll(() => log.getByText("Accepted", { exact: true }).elements()).toHaveLength(3);
      await expect.element(label).toHaveAttribute("data-testid", "map-active-goto");
    },
  );

  it.each(THEMES.flatMap((theme) => [390, 1100, 1440].map((width) => ({ theme, width }))))(
    "draws the picked redirect until arrival at $width px in the $theme theme",
    async ({ theme, width }) => {
      const mission = missionFaketory.build({ state: "ACTIVE", name: "Harbour run" });
      fakeDb.missions.add(mission);
      fakeDb.drones.add(droneFaketory.build({
        id: "d1",
        state: liveStateFaketory.build({ mission_id: mission.id, flight_state: "FLYING" }),
      }));
      onTestFinished(() => page.viewport(1280, 800));
      await page.viewport(width, 800);
      useTheme(theme);
      await renderView(`/drones/d1?mission=${mission.id}`);
      const map = page.getByRole("region", { name: "Fleet map" });
      const label = map.getByRole("button", { name: /^Go to · Drone d1(?:,|$)/ });

      const abort = await button("Abort").findElement();
      abort.scrollIntoView({ block: "center" });
      // Let the inspector settle after scrolling. A scroll deliberately dismisses an open RowMenu.
      await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      abort.focus({ preventScroll: true });
      await userEvent.keyboard("{ArrowDown}");
      await expect.element(page.getByRole("menuitem", { name: "Return home" })).toHaveFocus();
      await userEvent.keyboard("{End}");
      await expect.element(page.getByRole("menuitem", { name: "Go to a point" })).toHaveFocus();
      await userEvent.keyboard("{Enter}");
      (await button("Use map centre").findElement()).focus();
      await userEvent.keyboard("{Enter}");
      await page.getByRole("textbox", { name: "Altitude (m)" }).fill("30");
      await expect.element(label).toHaveAttribute("data-testid", "map-target-label");
      const target = {
        lat: Number(label.element().getAttribute("data-lat")),
        lon: Number(label.element().getAttribute("data-lon")),
      };
      button("Review Go to").element().focus();
      await userEvent.keyboard("{Enter}");
      await expect.element(page.getByRole("dialog", { name: "Abort the mission?" })).toMatchTextContent("Harbour run will end");
      expect(fakeDb.missions.requests).toEqual([]);
      button("Abort and go to").element().focus();
      await userEvent.keyboard("{Enter}");
      await expect.element(page.getByText("Go to sent. Waiting for the drone.")).toBeVisible();

      const command = fakeDb.commands.forDrone("d1")[0]!;
      expect(fakeDb.missions.requests).toMatchObject([{
        id: mission.id, action: "abort", body: { action: "GOTO", target: { ...target, altitude_m: 30 } },
      }]);
      const ended = fakeDb.missions.move(mission.id, "ABORTED");
      fakeSocket.push("mission.updated", ended);
      fakeSocket.push("command.updated", { ...command, status: "ACKED" });
      const observation = Date.now();
      fakeSocket.push("drone.state", droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ ts: new Date(observation).toISOString(), flight_state: "FLYING", target }),
      }));

      await expect.element(page.getByTitle("ABORTED", { exact: true })).toBeVisible();
      await expect.element(label).toHaveAttribute("data-testid", "map-active-goto");

      fakeSocket.push("drone.state", droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ ts: new Date(observation + 1).toISOString(), flight_state: "HOVERING", target: null }),
      }));
      await expect.element(label).not.toBeInTheDocument();
    },
  );

  it("drops an unknown mission intent and reports the error on the map", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1" }));
    const { router } = await renderView("/drones/d1?mission=unknown");

    await expect.element(page.getByText("Could not open this mission on the map.")).toBeVisible();
    await expect.poll(() => router.currentRoute.value.fullPath).toBe("/drones/d1");
  });

  it("shows a planner permission error when a viewer opens a New mission link", async () => {
    const { router } = await renderViewAs("viewer", "/?plan=new");

    await expect.element(page.getByText("Your role cannot plan a mission.")).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Add waypoint" })).not.toBeInTheDocument();
    await expect.poll(() => router.currentRoute.value.fullPath).toBe("/");
  });

  it("resizes a panel with the keyboard within its limits, and Home, End and Enter jump and reset", async () => {
    await renderView();
    focus("Resize fleet list");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "300");

    await userEvent.keyboard("{ArrowRight}");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "316");
    await userEvent.keyboard("{Shift>}{ArrowLeft}{/Shift}");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "252");
    await userEvent.keyboard("{Home}{ArrowLeft}");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "200");
    await userEvent.keyboard("{End}");
    const max = bar("Resize fleet list").element().getAttribute("aria-valuemax") ?? "";
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", max);
    await userEvent.keyboard("{Enter}");
    await expect.element(bar("Resize fleet list")).toHaveAttribute("aria-valuenow", "300");

    // The right panel grows when its divider moves left.
    focus("Resize drone panel");
    await userEvent.keyboard("{ArrowLeft}");
    await expect.element(bar("Resize drone panel")).toHaveAttribute("aria-valuenow", "356");
  });

  it("shows the layers menu above the map and the missions panel", async () => {
    await renderView();
    await userEvent.click(button("Missions"));
    await userEvent.click(button(/^Layers\./));

    const menu = page.getByRole("group", { name: "Map layers" });
    await expect.element(menu).toBeVisible();
    const box = menu.element().getBoundingClientRect();
    const points: Array<[number, number]> = [
      [box.left + 8, box.top + 8],
      [box.right - 8, box.top + 8],
      [box.left + 8, box.bottom - 8],
      [box.right - 8, box.bottom - 8],
    ];
    for (const [x, y] of points) {
      const hit = document.elementFromPoint(x, y);
      expect(menu.element().contains(hit)).toBe(true);
    }
  });

  it("resizes the empty alerts panel and map with a pointer drag", async () => {
    const { view } = await renderView();
    // The app shell supplies a fixed-height workspace on desktop.
    view.container.style.cssText = "height:100vh;display:flex;flex-direction:column";
    await expect.element(page.getByText("No open alerts")).toBeVisible();
    const tray = page.getByRole("region", { name: "Alerts" }).element();
    await expect.poll(() => tray.getBoundingClientRect().height).toBe(38);
    const trayHeight = tray.getBoundingClientRect().height;
    const handle = bar("Resize map and alerts");
    const initialHeight = Number(handle.element().getAttribute("aria-valuenow"));
    const mapHeight = () => Math.round(page.getByRole("region", { name: "Fleet map" }).element().getBoundingClientRect().height);
    const before = mapHeight();
    const rect = handle.element().getBoundingClientRect();
    const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
    expect(handle.element().contains(hit)).toBe(true);
    // A dot 50px above the bar's centre, placed in page coordinates so it stays put if the page scrolls.
    const target = document.createElement("div");
    target.style.cssText = `position: absolute; width: 2px; height: 2px; left: ${rect.left + window.scrollX + rect.width / 2}px; top: ${rect.top + window.scrollY + rect.height / 2 - 51}px`; // the dot is 2px: its centre is 1px below its top
    document.body.append(target);

    await userEvent.dragAndDrop(handle, target);
    target.remove();

    await expect.element(handle).toHaveAttribute("aria-valuenow", String(initialHeight - 50));
    expect(before - mapHeight()).toBeGreaterThanOrEqual(45);
    expect(before - mapHeight()).toBeLessThanOrEqual(55);
    expect(tray.getBoundingClientRect().height - trayHeight).toBeGreaterThanOrEqual(45);
  });

  it("gives a folded alert tray its compact height and restores rows when the divider is moved", async () => {
    fakeDb.alerts.add(alertFaketory.build({ severity: "WARNING" }));
    const { view } = await renderView();
    view.container.style.cssText = "height:100vh;display:flex;flex-direction:column";
    const toggle = page.getByRole("button", { name: /^1 open/ });
    await expect.element(toggle).toHaveAttribute("aria-expanded", "false");
    const trayHeight = () => page.getByRole("region", { name: "Alerts" }).element().getBoundingClientRect().height;
    await expect.poll(trayHeight).toBe(38);

    await userEvent.click(toggle);
    expect(trayHeight()).toBeGreaterThan(38);
    await userEvent.click(toggle);
    expect(trayHeight()).toBe(38);

    focus("Resize map and alerts");
    await userEvent.keyboard("{ArrowUp}");
    await expect.element(toggle).toHaveAttribute("aria-expanded", "true");
    await expect.poll(trayHeight).toBeGreaterThanOrEqual(120);
    const resized = trayHeight();
    await userEvent.click(toggle);
    await expect.poll(trayHeight).toBe(38);
    await userEvent.click(toggle);
    await expect.poll(trayHeight).toBe(resized);
  });

  it("makes room for a wrapped priority summary on a narrow screen", async () => {
    await page.viewport(390, 800);
    try {
      fakeDb.alerts.add(alertFaketory.build({ severity: "WARNING", drone_id: "d1" }));
      fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "North logistics relay for the remote hospital and regional emergency operations base" }));
      await renderView();

      const toggle = page.getByRole("button", { name: /^1 open.*North logistics relay/ });
      await expect.element(toggle).toHaveAttribute("aria-expanded", "false");
      const tray = page.getByRole("region", { name: "Alerts" }).element();
      await expect.poll(() => tray.getBoundingClientRect().height).toBeGreaterThan(38);
      const bar = toggle.element().getBoundingClientRect();
      expect(bar.right).toBeLessThanOrEqual(tray.getBoundingClientRect().right);
      expect(bar.bottom).toBeLessThanOrEqual(tray.getBoundingClientRect().bottom);
    } finally {
      await page.viewport(1280, 800);
    }
  });

  it.each([[844, 390], [800, 700], [1200, 400]])("lets the operator enlarge and resize the tray at %i by %i", async (width, height) => {
    await page.viewport(width, height);
    try {
      fakeDb.alerts.add(alertFaketory.build({ severity: "WARNING" }));
      await renderView();
      const toggle = page.getByRole("button", { name: /^1 open/ });
      const trayHeight = () => page.getByRole("region", { name: "Alerts" }).element().getBoundingClientRect().height;
      await expect.poll(trayHeight).toBe(38);

      await userEvent.click(toggle);
      expect(trayHeight()).toBeGreaterThanOrEqual(220);
      const expandedHeight = trayHeight();
      focus("Resize map and alerts");
      await userEvent.keyboard("{ArrowDown}");
      expect(trayHeight()).toBe(expandedHeight - 16);
    } finally {
      await page.viewport(1280, 800);
    }
  });

  it.each(ALL_ROLES)("shows a %s exactly the controls the role may use", async (role) => {
    // GOTO shows Pick on map: the drone is hovering, so the form can open on a command it can take.
    const id = `${NS}-d001`;
    fakeDb.drones.add(droneFaketory.build({ id, name: "Drone one" }));
    fakeDb.alerts.add(alertFaketory.build({ id: "00000000-0000-4000-8000-0000000000a1", drone_id: id, severity: "CRITICAL" })); // critical: the tray opens for it
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 1 }));
    const { pinia } = await renderViewAs(role, `/drones/${id}`);
    await expect.element(page.getByRole("region", { name: "Fleet map" })).toBeInTheDocument();
    await expect.element(page.getByText("Low battery", { exact: true })).toBeInTheDocument();
    await expect.poll(() => useSelectionStore(pinia).selectedId).toBe(id);
    if (SANDBOX_OWNERS.includes(role)) await userEvent.click(button("Break something (demo)"));
    if (OPERATORS.includes(role)) await userEvent.click(page.getByRole("group", { name: "Quick actions" }).getByRole("button", { name: "Go to…" }));

    for (const control of CONTROLS) {
      if (control.roles.includes(role)) await expect.element(control.find(), { message: control.name }).toBeInTheDocument();
      else await expect.element(control.find(), { message: control.name }).not.toBeInTheDocument();
    }
    // A new button has to be added to the table above (or, if it changes nothing, to the view-only list).
    const listed = CONTROLS.flatMap((control) => control.find().elements());
    const unlisted = page
      .getByRole("button")
      .elements()
      .filter((element) => !listed.includes(element) && !VIEW_ONLY_BUTTONS.some((known) => known.test(nameOf(element))));
    expect(unlisted.map(nameOf)).toEqual([]);
  });

  it("starts a first-time visitor's simulation by itself, with no welcome card", async () => {
    fakeDb.sandbox.enable();

    await renderViewAs("visitor");

    await expect.poll(() => fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true }]);
    await expect.element(page.getByRole("region", { name: "Fly a drone fleet" })).not.toBeInTheDocument();
  });

  it("welcomes back a visitor whose run is over, with a card over the map, the whole page around it, until the run starts", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ state: "STOPPED" }));
    await renderViewAs("visitor");
    const welcome = page.getByRole("region", { name: "Fly a drone fleet" });
    await expect.element(welcome).toBeVisible();
    await expect.element(page.getByRole("region", { name: "Fleet map" })).toBeVisible();
    await expect.element(page.getByRole("searchbox", { name: "Search drones by name or id" })).toBeVisible();
    await expect.element(page.getByRole("group", { name: "Side panel" })).toBeVisible();
    // Centred over the map, not over the list or the side panel.
    const card = welcome.element().getBoundingClientRect();
    const map = page.getByRole("region", { name: "Fleet map" }).element().getBoundingClientRect();
    expect(card.left).toBeGreaterThanOrEqual(map.left);
    expect(card.right).toBeLessThanOrEqual(map.right);
    expect(Math.abs((card.left + card.right) / 2 - (map.left + map.right) / 2)).toBeLessThan(2);
    expect(fakeDb.sandbox.starts).toEqual([]);

    await userEvent.click(page.getByRole("button", { name: "Start simulation" }));

    await expect.element(welcome).not.toBeInTheDocument();
    await expect.poll(() => fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true }]);
  });

  it("keeps the visitor's page when the run stops, and keeps the map to pick on", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 1 }));
    const { pinia } = await renderViewAs("visitor");
    await expect.poll(() => useSandboxStore(pinia).sandbox?.state).toBe("RUNNING");

    fakeSocket.push("sandbox.updated", fakeDb.sandbox.move({ state: "STOPPED", error: "idle_expired" }));

    await expect.element(page.getByTestId("fleet-simulation")).toHaveAttribute("data-state", "stopped");
    await expect.element(page.getByRole("region", { name: "Fleet map" })).toBeVisible();
    await expect.element(page.getByRole("group", { name: "Side panel" })).toBeVisible();
    await expect.element(page.getByRole("region", { name: "Fly a drone fleet" })).not.toBeInTheDocument();
    useMapPickStore(pinia).startPlacing(5); // what the New simulation dialog does, in the header
    await expect.element(page.getByRole("group", { name: "Pick on map" })).toBeInTheDocument();
  });

  it("puts a new visitor's first-order card at the foot of the map, and steps it aside for a map pick", async () => {
    const run = sandboxFaketory.build({ drone_count: 2 });
    fakeDb.sandbox.enable(run);
    fakeDb.drones.add(...run.drone_ids.map((id) => droneFaketory.build({ id, name: `Sandbox drone ${id.slice(-1)}` })));
    const view = await renderComponent(FleetView, { route: "/", user: { role: "visitor" } });
    const { pinia, router } = view;

    const card = page.getByRole("region", { name: "Your drones are flying. Give your first order." });
    await expect.element(card).toBeVisible();
    await expect.poll(() => router.currentRoute.value.path).toBe(`/drones/${run.drone_ids[0]}`);
    const box = card.element().getBoundingClientRect();
    const map = page.getByRole("region", { name: "Fleet map" }).element().getBoundingClientRect();
    expect([box.left >= map.left, box.right <= map.right, box.bottom <= map.bottom, box.top > map.top]).toEqual([true, true, true, true]);
    useMapPickStore(pinia).start();
    await expect.element(card).not.toBeInTheDocument();
    useSelectionStore(pinia).goToRequest = run.drone_ids[0]!; // one that no form took
    view.unmount();
    expect(useSelectionStore(pinia).goToRequest).toBeNull();
  });

  async function renderFirstAction() {
    const run = sandboxFaketory.build({ drone_count: 2 });
    fakeDb.sandbox.enable(run);
    fakeDb.drones.add(...run.drone_ids.map((id, i) => droneFaketory.build({ id, name: `Sandbox drone ${i + 1}` })));
    await renderComponent(FleetView, { route: "/", user: { role: "visitor" } });
    const card = page.getByTestId("first-action");
    await expect.element(card).toBeVisible();
    return card;
  }

  it("keeps the keyboard on the map after the first-action card is closed", async () => {
    const card = await renderFirstAction();
    (card.getByRole("button", { name: "Not now" }).element() as HTMLElement).focus();

    await userEvent.keyboard("{Enter}");

    await expect.element(card).not.toBeInTheDocument();
    await expect.element(page.getByRole("region", { name: "Fleet map" })).toHaveFocus();
  });

  it("puts the keyboard on the pick bar's Cancel after Go to on the first-action card", async () => {
    const card = await renderFirstAction();
    (card.getByRole("button", { name: "Go to… a point on the map" }).element() as HTMLElement).focus();

    await userEvent.keyboard("{Enter}");

    await expect.element(page.getByRole("group", { name: "Pick on map" }).getByRole("button", { name: "Cancel" })).toHaveFocus();
  });

  it("shows an admin their simulation beside the normal fleet, and never starts one", async () => {
    fakeDb.sandbox.enable();
    fakeDb.drones.add(droneFaketory.build({ id: "fleet-d001", name: "Courier" }));

    await renderViewAs("admin");

    await expect.element(page.getByRole("region", { name: "Fleet map" })).toBeInTheDocument();
    await expect.element(button(/Courier/).first()).toBeInTheDocument();
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("reads the fleet again when another account takes over the page", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier" }));
    const { pinia } = await renderViewAs("dispatcher");
    await expect.element(button(/Courier/).first()).toBeInTheDocument();
    fakeDb.sessions.start(userFaketory.build({ id: "00000000-0000-4000-8000-000000000002", role: "viewer" }));

    await useAuthStore(pinia).refresh();

    await expect.element(button(/Courier/).first()).toBeInTheDocument();
  });

  it("reports a failed save against its original aircraft after the dispatcher switches", async () => {
    let release = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    worker.use(missionEndpoints.respondWith("create", 422, { detail: "Invalid route", gate }));
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }), droneFaketory.build({ id: "d2", name: "Bravo" }));
    await renderView("/drones/d1");
    await userEvent.click(button("Missions"));
    await userEvent.click(button("Add waypoint"));
    await userEvent.fill(page.getByRole("textbox", { name: "Latitude" }), "32.01");
    await userEvent.fill(page.getByRole("textbox", { name: "Longitude" }), "34.81");
    await userEvent.click(button("Save plan"));
    await expect.poll(() => fakeDb.missions.requests.length).toBe(1);

    await userEvent.click(button(/ID d2\./));
    await expect.element(page.getByText("For Bravo")).toBeInTheDocument();
    release();

    const failure = page.getByText("Mission request for Alpha failed. Invalid route");
    await expect.element(failure).toBeVisible();
    await expect.element(button(/ID d2\./)).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(button("Dismiss"));
    await expect.element(failure).not.toBeInTheDocument();
  });

  it.each(["Drone", "Missions"])("drops the old mission route after selecting another aircraft on the %s tab", async (tab) => {
    fakeDb.drones.add(droneFaketory.build({ id: "d3", name: "Alpha" }), droneFaketory.build({ id: "d5", name: "Bravo" }));
    fakeDb.missions.add(missionFaketory.build({ drone_id: "d3", name: "Harbour run", state: "ABORTED" }));
    const { router } = await renderView("/drones/d5");
    const routeLabel = page.getByTestId("map-waypoint-label-1");
    await expect.element(button(/ID d5\./)).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(button("Missions"));
    await userEvent.click(button(/Harbour run.*Aborted/));

    await expect.element(button(/ID d3\./)).toHaveAttribute("aria-pressed", "true");
    await expect.poll(() => router.currentRoute.value.fullPath).toBe("/drones/d3");
    await expect.element(routeLabel).toBeInTheDocument();

    if (tab === "Drone") await userEvent.click(button("Drone"));
    await userEvent.click(button(/ID d5\./));
    if (tab === "Drone") await userEvent.click(button("Missions"));

    await expect.element(page.getByText("For Bravo")).toBeInTheDocument();
    await expect.element(routeLabel).not.toBeInTheDocument();
    await expect.poll(() => router.currentRoute.value.fullPath).toBe("/drones/d5");
  });

  it("swaps the right column for the missions, keeps the map, and applies mission.updated", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier" }));
    fakeDb.missions.add(missionFaketory.build({ drone_id: "d1", state: "DISPATCHING" }));
    await renderView();
    await userEvent.click(button("Missions"));
    await expect.element(page.getByRole("button", { name: /Dispatching.*Courier/ })).toBeInTheDocument();
    await expect.element(page.getByRole("region", { name: "Fleet map" })).toBeInTheDocument();
    await expect.element(page.getByText("Select a drone on the map or in the list")).not.toBeInTheDocument();

    fakeSocket.push("mission.updated", fakeDb.missions.move(missionFaketory.build().id, "ACTIVE"));

    await expect.element(page.getByRole("button", { name: /Active.*Courier/ })).toBeInTheDocument();
    await userEvent.click(button("Drone"));
    await expect.element(page.getByText("Select a drone on the map or in the list")).toBeInTheDocument();
  });
});
