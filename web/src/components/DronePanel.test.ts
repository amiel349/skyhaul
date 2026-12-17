import {
  commandFaketory,
  droneFaketory,
  droneStateEventFaketory,
  liveStateFaketory,
  missionFaketory,
  sandboxFaketory,
} from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useSandboxStore } from "../stores/sandbox";
import { useSelectionStore } from "../stores/selection";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { renderComponent } from "../../tests/render";
import DronePanel from "./DronePanel.vue";

// Renders DronePanel with its real children; the fleet store is filled through the fake GET /drones.
async function renderPanel(selected: string | null, ...drones: ReturnType<typeof droneFaketory.build>[]) {
  return renderPanelAs("dispatcher", selected, ...drones);
}

async function renderPanelAs(
  role: "admin" | "dispatcher" | "viewer",
  selected: string | null,
  ...drones: ReturnType<typeof droneFaketory.build>[]
) {
  fakeDb.drones.add(...drones);
  const view = await renderComponent(DronePanel, { route: "/", user: { role }, realtime: true });
  await useFleetStore(view.pinia).loadAll();
  useSelectionStore(view.pinia).select(selected);
  return { view, pinia: view.pinia, router: view.router, fleet: useFleetStore(view.pinia), selection: useSelectionStore(view.pinia) };
}

const shown = (value: string) => page.getByText(value, { exact: true });
const panel = () => page.getByRole("region", { name: "Drone", exact: true });
const commandForm = () => page.getByRole("form", { name: "Send a command" });
const details = () => page.getByRole("button", { name: "Details" });

// A fact's value is the <dd> after its <dt>. Terms and definitions pair up by position, so the label picks the value.
async function fact(label: string) {
  await expect.element(shown(label)).toBeInTheDocument();
  const labels = page.getByRole("term").elements().map((term) => term.textContent?.trim());
  return page.getByRole("definition").nth(labels.indexOf(label));
}

describe("DronePanel", () => {
  it("shows one empty state, and no command log, when nothing is selected", async () => {
    await renderPanel(null, droneFaketory.build());

    await expect.element(shown("Select a drone on the map or in the list")).toBeInTheDocument();
    expect(page.getByRole("region", { name: "Command log" }).elements()).toHaveLength(0);
    await expect.element(shown("No commands yet")).not.toBeInTheDocument();
  });

  it("shows the summary: name, state, battery with minutes left, speed, rounded altitude, target and time to it", async () => {
    const state = liveStateFaketory.build({
      flight_state: "HOVERING",
      battery_pct: 64,
      est_remaining_s: 725,
      position: { lat: 32.0123, lon: 34.8123, altitude_m: 39.30022839299909, heading_deg: 90, ground_speed_mps: 7 },
      target: { lat: 32.009, lon: 34.8 },
    });
    await renderPanel("d1", droneFaketory.build({ id: "d1", name: "Alpha", state }));

    await expect.element(shown("Alpha")).toBeInTheDocument();
    await expect.element(await fact("State")).toMatchTextContent("Hovering");
    await expect.element(page.getByTestId("drone-panel-flight-state")).toHaveAttribute("data-state", "HOVERING");
    await expect.element(page.getByTestId("drone-panel-flight-state")).toHaveAttribute("data-tone", "accent");
    await expect.element(await fact("Battery")).toMatchTextContent("64%");
    await expect.element(await fact("Battery")).toMatchTextContent("about 12 min left");
    await expect.element(await fact("Speed")).toMatchTextContent("7 m/s");
    await expect.element(await fact("Altitude")).toMatchTextContent("39 m");
    await expect.element(await fact("Target")).toMatchTextContent("32.00900, 34.80000");
  });

  it("keeps position, heading, armed, heartbeat, mission and id under Details, closed until asked", async () => {
    const state = liveStateFaketory.build({
      armed: true,
      position: { lat: 32.0123, lon: 34.8123, altitude_m: 42, heading_deg: 90, ground_speed_mps: 7 },
      last_heartbeat_at: "2026-01-01T00:00:09Z",
    });
    await renderPanel("d1", droneFaketory.build({ id: "d1", name: "Alpha", state }));
    await expect.element(details()).toHaveAttribute("aria-expanded", "false");
    await expect.element(shown("32.01230, 34.81230")).not.toBeVisible();

    await userEvent.click(details());

    await expect.element(await fact("Position")).toMatchTextContent("32.01230, 34.81230");
    await expect.element(await fact("Heading")).toMatchTextContent("90°");
    await expect.element(await fact("Armed")).toMatchTextContent("Yes");
    await expect.element(await fact("ID")).toMatchTextContent("d1");
    // The heartbeat is a relative time that carries the exact one for screen readers.
    await expect.element(page.getByTestId("drone-panel-heartbeat")).toHaveAttribute("datetime", "2026-01-01T00:00:09Z");
  });

  it("puts the drone's id in the tooltip of its name", async () => {
    await renderPanel("gw0-d001", droneFaketory.build({ id: "gw0-d001", name: "Alpha" }));

    await expect.element(shown("Alpha")).toHaveAttribute("title", "gw0-d001");
  });

  it("names the mission by its title, not its UUID, and by a short id when it is not known", async () => {
    const id = "6f1c1c2e-0000-4000-8000-000000000001";
    fakeDb.missions.add(missionFaketory.build({ id, drone_id: "d1", name: "Perimeter sweep", state: "ACTIVE" }));
    await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ mission_id: id }) }));
    await userEvent.click(details());

    await expect.element(await fact("Mission")).toMatchTextContent("Perimeter sweep");
    await expect.element(page.getByText(id)).not.toBeInTheDocument();
  });

  it("updates the values when a drone.state event arrives for the open drone", async () => {
    await renderPanel("d1", droneFaketory.build({ id: "d1" }));
    await expect.element(await fact("Battery")).toMatchTextContent("80%");

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ battery_pct: 55, ts: "2026-01-01T00:00:20.000Z" }),
      }),
    );

    await expect.element(await fact("Battery")).toMatchTextContent("55%");
  });

  it("says Waiting for telemetry, never null or 0, for a drone that has not reported yet", async () => {
    await renderPanel("d3", droneFaketory.build({ id: "d3", state: null }));

    await expect.element(shown("Waiting for telemetry")).toBeInTheDocument();
    expect(page.getByRole("definition").elements().filter((el) => el.textContent?.includes("null"))).toHaveLength(0);
  });

  it("shows LOW under 20% and CRITICAL under 10% in words", async () => {
    await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ battery_pct: 15 }) }));
    await expect.element(await fact("Battery")).toMatchTextContent("LOW 15%");
    // data-critical exists only as a data attribute, so the battery is found by its test id.
    await expect.element(page.getByTestId("drone-panel-battery")).toHaveAttribute("data-critical", "false");

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ battery_pct: 7, ts: "2026-01-01T00:00:20.000Z" }),
      }),
    );

    await expect.element(await fact("Battery")).toMatchTextContent("CRITICAL 7%");
    await expect.element(page.getByTestId("drone-panel-battery")).toHaveAttribute("data-critical", "true");
  });

  it("says Link lost once, in one banner with how long ago, and dims the facts instead of making them red italics", async () => {
    await renderPanel(
      "d1",
      droneFaketory.build({
        id: "d1",
        state: liveStateFaketory.build({ link: "LOST", last_seen_at: "2026-01-01T00:00:05Z" }),
      }),
    );

    const banner = page.getByRole("status").filter({ hasText: "Link lost" });
    await expect.element(banner).toMatchTextContent("values are the last received");
    await expect.element(banner.getByRole("time")).toHaveAttribute("datetime", "2026-01-01T00:00:05Z");
    expect(document.body.textContent?.match(/Link lost/gi)).toHaveLength(1);
    await expect.element(await fact("Last known battery")).toBeVisible();
    await expect.element(page.getByTestId("drone-panel-remaining")).not.toBeInTheDocument();
    const value = (await fact("Speed")).element();
    expect(getComputedStyle(value).fontStyle).toBe("normal");
    // data-stale exists only as a data attribute, so the facts list is found by its test id.
    await expect.element(page.getByTestId("drone-panel-facts")).toHaveAttribute("data-stale", "true");
  });

  it("closes with a message and a way back when the open drone is removed", async () => {
    const { fleet } = await renderPanel("d1", droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" }));
    await expect.element(shown("Drone d1")).toBeInTheDocument();

    fleet.drones.delete("d1");
    fleet.drones.set("d2", { ...fleet.drones.get("d2")!, name: "renamed" }); // a change the watcher sees

    await expect.element(page.getByRole("alert")).toMatchTextContent("Drone d1 was removed");
    await expect.element(page.getByRole("button", { name: "Back to fleet" })).toBeInTheDocument();
  });

  it("turns Follow on and off with an icon toggle named Follow on map", async () => {
    const { selection } = await renderPanel("d1", droneFaketory.build({ id: "d1" }));

    const follow = page.getByRole("button", { name: "Follow on map" });
    await expect.element(follow).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(follow);
    expect(selection.follow).toBe(true);
    await expect.element(follow).toHaveAttribute("aria-pressed", "true");

    await userEvent.click(follow);
    expect(selection.follow).toBe(false);
  });

  it("shows an empty state with Back to fleet for an id the API answers 404 for, and goes back to the fleet", async () => {
    const { selection, router } = await renderPanel(null, droneFaketory.build({ id: "d1" }));
    await router.push("/drones/nope");

    await selection.open("nope");

    await expect.element(page.getByRole("alert")).toMatchTextContent("Drone not found");
    await userEvent.click(page.getByRole("button", { name: "Back to fleet" }));
    await expect.poll(() => router.currentRoute.value.name).toBe("fleet");
    expect(selection.notFoundId).toBeNull();
  });

  it("renders a hostile drone name as text, never as HTML", async () => {
    const hostile = '<img src=x onerror="alert(1)">';
    await renderPanel("d1", droneFaketory.build({ id: "d1", name: hostile }));

    await expect.element(shown(hostile)).toBeInTheDocument();
    expect(page.getByRole("img").elements()).toHaveLength(0);
  });

  it("shows the command form and the compact log for the open drone to a dispatcher", async () => {
    fakeDb.commands.add(commandFaketory.build({ id: "cmd-d1", drone_id: "d1", type: "LAND" }));

    await renderPanel("d1", droneFaketory.build({ id: "d1" }));

    await expect.element(commandForm()).toBeInTheDocument();
    await expect.element(page.getByRole("region", { name: "Command log" })).toBeInTheDocument();
    await expect.element(page.getByRole("listitem")).toMatchTextContent("Land");
  });

  it("gives the form the drone's live state, so it says why a command cannot work", async () => {
    const { pinia } = await renderPanel(
      "d1",
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ flight_state: "LANDED" }) }),
    );

    useConnectionStore(pinia).set("live");

    await expect.element(commandForm().getByRole("button", { name: "Unavailable commands" })).toBeInTheDocument();
  });

  it("tells the form the link is lost", async () => {
    await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ link: "LOST" }) }));

    await expect.element(commandForm().getByRole("status")).toMatchTextContent("may not receive");
  });

  it("offers Break something, folded, for a drone of the user's own running simulation", async () => {
    const run = sandboxFaketory.build();
    fakeDb.sandbox.enable(run);
    const id = run.drone_ids[0]!;
    const { pinia } = await renderPanelAs("admin", id, droneFaketory.build({ id }));

    await useSandboxStore(pinia).refresh();

    await expect.element(page.getByRole("button", { name: "Break something (demo)" })).toHaveAttribute("aria-expanded", "false");
  });

  it("shows no command form and no command log to a viewer", async () => {
    await renderPanelAs("viewer", "d1", droneFaketory.build({ id: "d1" }));

    await expect.element(shown("Drone d1")).toBeInTheDocument();
    expect(commandForm().elements()).toHaveLength(0);
    expect(page.getByRole("region", { name: "Command log" }).elements()).toHaveLength(0);
  });

  // 1000 m north of the faketory position at the default 10 m/s: 100 s, "about 2 min".
  const TARGET = { lat: 32.009, lon: 34.8 };

  it("shows the time to the target while FLYING toward one", async () => {
    await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ target: TARGET }) }));

    await expect.element(await fact("Time to target")).toMatchTextContent("about 2 min");
  });

  it("adds the landing to the time of a RETURNING drone", async () => {
    // 400 m at 2 m/s plus 20 m of descent at 2 m/s: 210 s.
    const state = liveStateFaketory.build({ flight_state: "RETURNING", target: { lat: 32.0036, lon: 34.8 }, cruise_mps: 2 });

    await renderPanel("d1", droneFaketory.build({ id: "d1", state }));

    await expect.element(await fact("Time to target")).toMatchTextContent("about 4 min");
  });

  it.each(["HOVERING", "LANDING", "LANDED", "ARMED"] as const)("hides the time to the target when %s", async (flight_state) => {
    await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ flight_state, target: TARGET }) }));

    await expect.element(shown("State")).toBeInTheDocument();
    await expect.element(shown("Time to target")).not.toBeInTheDocument();
  });

  it("hides the time to the target, and the target, when the drone has none", async () => {
    await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ target: null }) }));

    await expect.element(shown("State")).toBeInTheDocument();
    await expect.element(shown("Time to target")).not.toBeInTheDocument();
    await expect.element(shown("Target")).not.toBeInTheDocument();
  });

  it("says unknown when the link is lost", async () => {
    await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ target: TARGET, link: "LOST" }) }));

    await expect.element(await fact("Time to target")).toMatchTextContent("unknown");
  });

  it("shows a Delayed chip once the trip takes 50% longer than first estimated", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
    await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ target: TARGET }) }));
    await expect.element(await fact("Time to target")).toMatchTextContent("about 2 min");

    // The trip is watched all along (a track nobody reads for 45 s starts afresh): 240 s on a first estimate of about 100 s.
    for (const seconds of [40, 80, 120, 160, 200, 240]) {
      vi.setSystemTime(new Date(Date.parse("2026-01-01T00:00:00Z") + seconds * 1000));
      fakeSocket.push("drone.state",
        droneStateEventFaketory.build({
          drone_id: "d1",
          state: liveStateFaketory.build({ target: TARGET, battery_pct: 80 - seconds / 20, ts: new Date(Date.now()).toISOString() }),
        }),
      );
      await nextTick(); // the panel reads the estimate on every render: it is read all along
    }

    await expect.element(page.getByTestId("drone-panel-eta").getByText("Delayed", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByTestId("drone-panel-eta")).toMatchTextContent("Delayed");
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderPanel(
      "d1",
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ link: "LOST", target: TARGET, last_seen_at: "2026-01-01T00:00:05Z" }) }),
    );
    await expect.element(page.getByRole("status").filter({ hasText: "Link lost" })).toBeInTheDocument();
    await userEvent.click(details());

    expect(await axeViolations()).toEqual([]);
  });

  it.each([390, 1100])("keeps the whole inspector inside a column of %i px", async (width) => {
    const { view } = await renderPanel("d1", droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ target: TARGET }) }));
    (view.container as HTMLElement).style.width = `${Math.min(width, 340)}px`;

    await expect.element(commandForm()).toBeInTheDocument();
    const box = panel().element().getBoundingClientRect();
    expect(panel().element().scrollWidth).toBeLessThanOrEqual(Math.ceil(box.width));
  });
});
