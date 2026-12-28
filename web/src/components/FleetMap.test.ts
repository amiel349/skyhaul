import L from "leaflet";
import { commandFaketory, droneFaketory, droneStateEventFaketory, liveStateFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it, onTestFinished, vi } from "vitest";
import { nextTick } from "vue";
import area from "../../../contracts/geo/demo-area.v1.json";
import type { Command } from "../api/types";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useSelectionStore } from "../stores/selection";
import { DEFAULT_ATTRIBUTION } from "./tiles";
import { token, useThemeStore } from "../theme/theme";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { renderComponent } from "../../tests/render";
import FleetMap from "./FleetMap.vue";

// Renders only FleetMap, in a real browser (real canvas, real ResizeObserver), inside a box with a size.
// The fleet store is filled through the fake GET /drones.
async function renderMap(...drones: ReturnType<typeof droneFaketory.build>[]) {
  fakeDb.drones.add(...drones);
  const view = await renderComponent(FleetMap, { realtime: true });
  const { pinia } = view;
  // A grid box with a fixed size, so the map card stretches to fill it.
  view.container.style.cssText = "display: grid; grid-template-rows: 1fr; width: 600px; height: 400px";
  await useFleetStore(pinia).loadAll();
  return { pinia, container: view.container, unmount: view.unmount };
}

// A few frames: for what a pan, a new path or a drag's inertia queues.
const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));
const settleCanvas = async () => {
  await frame();
  await frame();
  await frame();
};

const fleetMap = () => page.getByRole("region", { name: "Fleet map" });
// A marker's label is the drone's name. Its position, link and selection exist only as data attributes on that label.
const marker = (name: string) => page.getByText(name);

const at = (lat: number, lon: number) => ({ lat, lon, altitude_m: 42, heading_deg: 0, ground_speed_mps: 5 });

let seconds = 0;
/** A `drone.state` event, newer than the one before it, that puts the drone at `lat`, `lon`. */
const move = (id: string, lat: number, lon = 34.8) =>
  droneStateEventFaketory.build({
    drone_id: id,
    state: liveStateFaketory.build({ position: at(lat, lon), ts: new Date(Date.UTC(2026, 0, 1, 1, 0, ++seconds)).toISOString() }),
  });

const trailPoints = (count: number) => expect.element(fleetMap()).toHaveAttribute("data-trail-points", String(count));
const layersButton = () => page.getByRole("button", { name: /^Layers\./ });
const trailMode = () => page.getByRole("combobox", { name: "Trails" });
const showAllHomes = () => page.getByRole("checkbox", { name: "Show all homes" });
const pickBar = () => page.getByRole("group", { name: "Pick on map" });
/** Trails and homes live behind the Layers button. */
const sized = <V extends { container: HTMLElement }>(view: V): V => {
  view.container.style.cssText = "display: grid; grid-template-rows: 1fr; width: 600px; height: 400px";
  return view;
};
async function openLayers() {
  if (layersButton().element().getAttribute("aria-expanded") !== "true") await userEvent.click(layersButton());
}
const selectedHome = (name: string) => page.getByRole("button", { name: new RegExp(`^Home · ${name}`) });
const goto = (name: string) => page.getByRole("button", { name: new RegExp(`^Go to · ${name}`) });
const home = (name: string) => page.getByRole("img", { name: `Home · ${name}` });

// Lines are canvas pixels with no DOM, so they are read from Leaflet itself. Call before rendering.
function watchLines() {
  const added = vi.spyOn(L.Map.prototype, "addLayer");
  const lines = (): L.Polyline[] => {
    const found: L.Polyline[] = [];
    (added.mock.contexts[0] as L.Map).eachLayer((layer) => {
      if (layer instanceof L.Polyline) found.push(layer);
    });
    return found;
  };
  return {
    trails: () => lines().filter((line) => !line.options.dashArray),
    dashed: () => lines().filter((line) => line.options.dashArray),
  };
}
const ends = (line: L.Polyline) => (line.getLatLngs() as L.LatLng[]).map(({ lat, lng }) => [lat, lng]);
const mapIsReady = async () => {
  await vi.waitFor(() => expect(Number(fleetMap().element().getAttribute("data-zoom"))).toBeGreaterThan(0));
  await settleCanvas();
};

describe("FleetMap", () => {
  it("draws a marker for each drone with a position, and none for one without", async () => {
    await renderMap(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ position: at(32.0123, 34.8123) }) }),
      droneFaketory.build({ id: "d2", state: null }),
    );

    await expect.element(fleetMap()).toHaveAttribute("data-marker-count", "1");
    const label = marker("Drone d1");
    await expect.element(label).toHaveAttribute("data-lat", "32.0123");
    await expect.element(label).toHaveAttribute("data-lon", "34.8123");
  });

  it("highlights the marker of the selected drone", async () => {
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }));
    await expect.element(marker("Drone d1")).toHaveAttribute("data-selected", "false");

    useSelectionStore(pinia).select("d1");

    await expect.element(marker("Drone d1")).toHaveAttribute("data-selected", "true");
  });

  it("moves a marker on an event and marks a LOST drone with a text label", async () => {
    await renderMap(droneFaketory.build({ id: "d1" }));
    await expect.element(marker("Drone d1")).toHaveAttribute("data-link", "UP");

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ link: "LOST", position: at(32.5, 34.9), ts: "2026-01-01T00:01:00.000Z" }),
      }),
    );

    const label = marker("Drone d1 (link lost)");
    await expect.element(label).toHaveAttribute("data-link", "LOST");
    await expect.element(label).toMatchTextContent("link lost");
    await expect.element(label).toHaveAttribute("data-lat", "32.5");
  });

  it("moves the drawn marker north on the screen when the drone moves north", async () => {
    await renderMap(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ position: at(32.0, 34.8) }) }),
    );
    await mapIsReady();
    const top = () => marker("Drone d1").element().getBoundingClientRect().top;
    const before = top();

    fakeSocket.push("drone.state", move("d1", 32.02));

    // The data attributes follow the event on their own; only Leaflet moving the marker moves its label.
    await expect.poll(top).toBeLessThan(before - 5);
  });

  it("keeps the followed drone centred as it moves", async () => {
    const { pinia } = await renderMap(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ position: at(32.0, 34.8) }) }),
    );
    const selection = useSelectionStore(pinia);
    selection.select("d1");
    selection.setFollow(true);

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ position: at(32.01, 34.81), ts: "2026-01-01T00:01:00.000Z" }),
      }),
    );

    // Leaflet pans in whole pixels, so the centre lands within a pixel of the drone.
    const centre = (name: string) => () => Number(fleetMap().element().getAttribute(name));
    await expect.poll(centre("data-center-lat")).toBeCloseTo(32.01, 3);
    await expect.poll(centre("data-center-lon")).toBeCloseTo(34.81, 3);
  });

  it("turns Follow off when the map is dragged", async () => {
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }));
    const selection = useSelectionStore(pinia);
    selection.select("d1");
    selection.setFollow(true);
    const map = fleetMap();
    await expect.element(map).toBeInTheDocument();
    // Leaflet's own pane has no role or text, so it is the one element found by class.
    const pane = map.element().querySelector(".leaflet-map-pane")!;
    const mouse = (type: string, x: number, y: number, target: EventTarget) =>
      target.dispatchEvent(
        new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, clientX: x, clientY: y, view: window }),
      );

    // Leaflet's own drag handling: press on the map, move the pointer, release.
    mouse("mousedown", 200, 200, pane);
    mouse("mousemove", 230, 215, pane);
    mouse("mousemove", 260, 230, pane);
    await vi.waitFor(() => expect(selection.follow).toBe(false)); // Leaflet fired dragstart
    mouse("mouseup", 260, 230, pane);
    await settleCanvas(); // Leaflet's drag inertia pans in a frame it cannot cancel: let it run before the map goes
  });

  it("does not re-centre or redraw the followed drone when another drone updates", async () => {
    const { pinia } = await renderMap(
      droneFaketory.build({ id: "d1", name: "Alpha", state: liveStateFaketory.build({ position: at(32.0, 34.8) }) }),
      droneFaketory.build({ id: "d2", name: "Bravo", state: liveStateFaketory.build({ position: at(32.1, 34.9) }) }),
    );
    const selection = useSelectionStore(pinia);
    selection.select("d1");
    selection.setFollow(true);
    const d1Label = marker("Alpha");
    await expect.element(d1Label).toHaveAttribute("data-selected", "true");
    const before = d1Label.element();
    const pan = vi.spyOn(L.Map.prototype, "panTo");
    pan.mockClear();

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d2",
        state: liveStateFaketory.build({ position: at(32.2, 34.95), ts: "2026-01-01T00:01:00.000Z" }),
      }),
    );

    await expect.element(marker("Bravo")).toHaveAttribute("data-lat", "32.2");
    expect(pan).not.toHaveBeenCalled();
    expect(marker("Alpha").element()).toBe(before);
  });

  it("in pick mode shows the crosshair and the pick bar, and Escape or Cancel leaves it without picking", async () => {
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }));
    const pick = useMapPickStore(pinia);
    const banner = pickBar();

    pick.start();

    await expect.element(banner).toMatchTextContent("Pick the target");
    expect(getComputedStyle(fleetMap().element()).cursor).toBe("crosshair");
    await userEvent.keyboard("{Escape}");
    await expect.element(banner).not.toBeInTheDocument();
    pick.start();
    await userEvent.click(banner.getByRole("button", { name: "Cancel" }));
    await expect.element(banner).not.toBeInTheDocument();
    expect(pick.picked).toBeNull();
    expect(pick.target).toBeNull();
  });

  it("draws a named draft target and connects it to the selected drone after a pick", async () => {
    const lines = watchLines();
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1", home: area.center }));
    useSelectionStore(pinia).select("d1");
    await expect.element(selectedHome("Drone d1")).toBeVisible();
    const pick = useMapPickStore(pinia);
    pick.start();
    await vi.waitFor(() => expect(Number(fleetMap().element().getAttribute("data-zoom"))).toBeGreaterThan(0));
    await frame();
    await frame();

    await userEvent.click(fleetMap()); // the middle of the map: a real click

    const centre = (name: string) => Number(fleetMap().element().getAttribute(name));
    const label = goto("Drone d1");
    await expect.element(label).toBeInTheDocument();
    expect(Number(label.element().getAttribute("data-lat"))).toBeCloseTo(centre("data-center-lat"), 3);
    expect(Number(label.element().getAttribute("data-lon"))).toBeCloseTo(centre("data-center-lon"), 3);
    expect(pick.picked).toEqual({ lat: Number(label.element().getAttribute("data-lat")), lon: Number(label.element().getAttribute("data-lon")) });
    await expect.element(label).toHaveAttribute("data-testid", "map-target-label");
    expect(lines.dashed().map(ends)).toContainEqual([
      [32, 34.8],
      [pick.picked?.lat, pick.picked?.lon],
    ]);
    await expect.element(pickBar()).not.toBeInTheDocument();
    useSelectionStore(pinia).select(null);
    await expect.element(label).not.toBeInTheDocument();
    expect(lines.dashed()).toHaveLength(0);
  });

  it("ignores a click on the map when pick mode is off", async () => {
    const { pinia } = await renderMap();
    const pick = useMapPickStore(pinia);
    await vi.waitFor(() => expect(Number(fleetMap().element().getAttribute("data-zoom"))).toBeGreaterThan(0));
    await frame();
    await frame();

    await userEvent.click(fleetMap()); // an ordinary click, not picking

    expect(pick.picked).toBeNull();
    expect(pick.target).toBeNull();
    await expect.element(page.getByText(/^Go to · /)).not.toBeInTheDocument();
  });

  it("does not pick when the map is dragged, and the map still pans", async () => {
    const { pinia } = await renderMap();
    const pick = useMapPickStore(pinia);
    pick.start();
    await vi.waitFor(() => expect(Number(fleetMap().element().getAttribute("data-zoom"))).toBeGreaterThan(0));
    await frame();
    await frame();
    const before = fleetMap().element().getAttribute("data-center-lon");

    await userEvent.pointer([
      { target: fleetMap(), coords: { x: 250, y: 200 }, keys: "[MouseLeft>]" },
      { coords: { x: 300, y: 215 } },
      { coords: { x: 350, y: 230 } },
      { keys: "[/MouseLeft]" },
    ]);

    await expect.poll(() => fleetMap().element().getAttribute("data-center-lon")).not.toBe(before);
    expect(pick.picked).toBeNull();
    expect(pick.active).toBe(true);
    await settleCanvas(); // Leaflet's drag inertia pans in a frame it cannot cancel: let it run before the map goes
  });

  it("places numbered start points for a new simulation, by click or at the map centre, until all are placed", async () => {
    const { pinia } = await renderMap();
    await mapIsReady();
    const pick = useMapPickStore(pinia);

    pick.startPlacing(2);
    await expect.element(pickBar()).toMatchTextContent("Drone 1 of 2");
    await userEvent.click(page.getByRole("button", { name: "Use map centre" }));
    await expect.element(pickBar()).toMatchTextContent("Drone 2 of 2");
    await userEvent.click(fleetMap(), { position: { x: 300, y: 150 } });

    await expect.element(pickBar()).not.toBeInTheDocument();
    await expect.element(page.getByText("1", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByText("2", { exact: true })).toBeInTheDocument();
    expect(pick.positions).toHaveLength(2);
    expect(pick.positions[0]?.lat).toBeCloseTo(area.center.lat, 2);
    expect(pick.picked).toBeNull();
  });

  it("refuses a start point outside the demo area, and Escape ends placing on a map opened for it", async () => {
    const { pinia } = await renderComponent(FleetMap).then((view) => {
      view.container.style.cssText = "display: grid; grid-template-rows: 1fr; width: 600px; height: 400px";
      return view;
    });
    await mapIsReady();
    const pick = useMapPickStore(pinia);
    pick.startPlacing(2);

    pick.pick(area.bounds.lat_max + 1, area.center.lon);
    await expect.element(page.getByRole("alert")).toHaveTextContent("Pick a point inside the demo area");
    await userEvent.keyboard("{Escape}");

    await expect.element(pickBar()).not.toBeInTheDocument();
    expect(pick.positions).toEqual([]);
  });

  it("accepts a click outside the demo area and warns about it", async () => {
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }));
    useSelectionStore(pinia).select("d1");
    const pick = useMapPickStore(pinia);
    await vi.waitFor(() => expect(Number(fleetMap().element().getAttribute("data-zoom"))).toBeGreaterThan(0));
    const zoom = () => Number(fleetMap().element().getAttribute("data-zoom"));
    await frame();
    await frame();
    const start = zoom();
    // One zoom animation at a time: Leaflet ignores a click that lands while one runs.
    for (let i = 1; i <= 3; i++) {
      await userEvent.click(page.getByRole("button", { name: "Zoom out" }));
      await expect.poll(zoom).toBeLessThanOrEqual(start - i);
    }
    await frame();
    await frame();
    pick.start();
    const box = fleetMap().element().getBoundingClientRect();

    await userEvent.click(fleetMap(), { position: { x: box.width - 20, y: box.height - 20 } });

    await expect.element(page.getByText("Outside the demo area, the drone may refuse it")).toBeInTheDocument();
    await expect.element(goto("Drone d1")).toBeInTheDocument();
  });

  it("pauses Follow while picking and resumes it afterwards", async () => {
    const { pinia } = await renderMap(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ position: at(32.0, 34.8) }) }),
    );
    const selection = useSelectionStore(pinia);
    const pick = useMapPickStore(pinia);
    selection.select("d1");
    selection.setFollow(true);
    await expect.element(marker("Drone d1")).toHaveAttribute("data-selected", "true");
    pick.start();
    const pan = vi.spyOn(L.Map.prototype, "panTo");
    pan.mockClear();

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ position: at(32.01, 34.81), ts: "2026-01-01T00:01:00.000Z" }),
      }),
    );
    await expect.element(marker("Drone d1")).toHaveAttribute("data-lat", "32.01");

    expect(pan).not.toHaveBeenCalled();
    expect(selection.follow).toBe(true);
    pick.cancel();
    await vi.waitFor(() => expect(pan).toHaveBeenCalled());
  });

  it("renders a hostile drone name as text, never as HTML", async () => {
    const hostile = '<img src=x onerror="alert(1)">';
    await renderMap(droneFaketory.build({ id: "d1", name: hostile }));

    await expect.element(page.getByText(hostile, { exact: true })).toBeInTheDocument();
    expect(page.getByRole("img").elements()).toHaveLength(0);
  });

  it("loads no tiles under test", async () => {
    vi.stubEnv("VITE_TILE_URL", "https://tiles.example/{z}/{x}/{y}.png");
    const { container } = await renderMap(droneFaketory.build({ id: "d1" }));

    await expect.element(fleetMap()).toHaveAttribute("data-tile-url", "");
    expect(container.querySelector(".leaflet-tile")).toBeNull();
  });

  it("opens on the Tel Aviv area and does not re-fit when a drone moves", async () => {
    const fit = vi.spyOn(L.Map.prototype, "fitBounds");
    await renderMap(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ position: at(32.05, 34.79) }) }),
    );

    // The box gets its size after the mount; the map fits the area once it has one.
    await vi.waitFor(() => expect(fit).toHaveBeenCalled());
    const centre = (name: string) => () => Number(fleetMap().element().getAttribute(name));
    await expect.poll(centre("data-center-lat")).toBeCloseTo(area.center.lat, 2);
    await expect.poll(centre("data-center-lon")).toBeCloseTo(area.center.lon, 2);
    expect(centre("data-center-lat")()).toBeGreaterThan(area.bounds.lat_min);
    expect(centre("data-center-lat")()).toBeLessThan(area.bounds.lat_max);
    expect(centre("data-center-lon")()).toBeGreaterThan(area.bounds.lon_min);
    expect(centre("data-center-lon")()).toBeLessThan(area.bounds.lon_max);
    await frame();
    await frame();
    const fitsBefore = fit.mock.calls.length;

    fakeSocket.push("drone.state",
      droneStateEventFaketory.build({
        drone_id: "d1",
        state: liveStateFaketory.build({ position: at(32.06, 34.8), ts: "2026-01-01T00:01:00.000Z" }),
      }),
    );
    await expect.element(marker("Drone d1")).toHaveAttribute("data-lat", "32.06");

    expect(fit.mock.calls.length).toBe(fitsBefore);
  });

  it("keeps fitting the area while the box settles, so a half-laid-out first size does not stick", async () => {
    const { container } = await renderMap(droneFaketory.build({ id: "d1", state: null }));
    container.style.width = "260px";
    container.style.height = "160px";
    await expect.poll(() => Number(fleetMap().element().getAttribute("data-zoom"))).toBeGreaterThan(0);
    await frame();
    await frame();
    const small = Number(fleetMap().element().getAttribute("data-zoom"));

    container.style.width = "900px";
    container.style.height = "600px";

    await expect.poll(() => Number(fleetMap().element().getAttribute("data-zoom"))).toBeGreaterThan(small);
    await expect.poll(() => Number(fleetMap().element().getAttribute("data-center-lon"))).toBeCloseTo(area.center.lon, 2);
  });

  it("re-measures itself when its box changes size", async () => {
    const invalidate = vi.spyOn(L.Map.prototype, "invalidateSize");
    const { container } = await renderMap(droneFaketory.build({ id: "d1" }));
    await expect.element(fleetMap()).toBeInTheDocument();
    invalidate.mockClear();

    container.style.width = "400px";

    await vi.waitFor(() => expect(invalidate).toHaveBeenCalled());
  });

  it("keeps a visible selected aircraft and its label above the bottom edge when the map shrinks", async () => {
    const moved = vi.spyOn(L.Map.prototype, "invalidateSize");
    const { pinia, container } = await renderMap(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ position: at(area.center.lat, area.center.lon) }) }),
    );
    await mapIsReady();
    await userEvent.click(page.getByRole("button", { name: "Zoom in" }));
    useSelectionStore(pinia).select("d1");
    await expect.element(marker("Drone d1")).toHaveAttribute("data-selected", "true");
    // Leaflet owns the viewport and tooltip geometry. The spy exposes its real map instance.
    const map = moved.mock.contexts[0] as L.Map;
    // The browser suite omits attribution by default. Add the production control for this geometry check.
    map.attributionControl = L.control.attribution({ prefix: false }).addAttribution(DEFAULT_ATTRIBUTION).addTo(map);
    map.panTo([area.center.lat, area.center.lon], { animate: false });
    map.panBy([0, -152], { animate: false });
    await settleCanvas();

    container.style.height = "240px";

    await expect.poll(() => map.getSize().y).toBeLessThan(250);
    await expect.poll(() => {
      // Leaflet places the label inside a padded tooltip, above its attribution controls.
      const label = marker("Drone d1").element().closest(".leaflet-tooltip")!;
      const attribution = map.attributionControl.getContainer()!;
      return attribution.getBoundingClientRect().top - label.getBoundingClientRect().bottom;
    }).toBeGreaterThanOrEqual(0);
  });

  it("does not pull an off-screen selected aircraft into view when the map shrinks", async () => {
    const resized = vi.spyOn(L.Map.prototype, "invalidateSize");
    const { pinia, container } = await renderMap(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ position: at(area.center.lat, area.center.lon) }) }),
    );
    await mapIsReady();
    await userEvent.click(page.getByRole("button", { name: "Zoom in" }));
    useSelectionStore(pinia).select("d1");
    await expect.element(marker("Drone d1")).toHaveAttribute("data-selected", "true");
    // Leaflet owns the viewport. Use the real map retained by the resize spy to pan off the aircraft.
    const map = resized.mock.contexts[0] as L.Map;
    const aircraft = L.latLng(area.center.lat, area.center.lon);
    map.panBy([0, -map.getSize().y], { animate: false });
    await settleCanvas();
    expect(map.getBounds().contains(aircraft)).toBe(false);
    const centre = map.getCenter();

    container.style.height = "240px";

    await expect.poll(() => map.getSize().y).toBeLessThan(250);
    await settleCanvas();
    expect(map.getBounds().contains(aircraft)).toBe(false);
    expect(map.project(map.getCenter()).distanceTo(map.project(centre))).toBeLessThanOrEqual(1);
  });

  it("stops fitting the area once the user has taken over the map", async () => {
    const fit = vi.spyOn(L.Map.prototype, "fitBounds");
    const { container } = await renderMap(droneFaketory.build({ id: "d1", state: null }));
    await vi.waitFor(() => expect(fit).toHaveBeenCalled());
    await frame();
    await frame();
    await userEvent.click(page.getByRole("button", { name: "Zoom in" })); // a hand on the map
    const fitsBefore = fit.mock.calls.length;
    const invalidate = vi.spyOn(L.Map.prototype, "invalidateSize");
    invalidate.mockClear();

    container.style.width = "450px";
    await vi.waitFor(() => expect(invalidate).toHaveBeenCalled()); // the resize was seen

    expect(fit.mock.calls.length).toBe(fitsBefore); // and did not snap the view back to the area
  });

  it("has no title row and no dev hint above or on the map, even for drones that have no position", async () => {
    await renderMap(droneFaketory.build({ id: "d1", state: null }));
    await expect.element(fleetMap()).toBeInTheDocument();

    expect(page.getByRole("heading").elements()).toHaveLength(0);
    await expect.element(page.getByText("Live map")).not.toBeInTheDocument();
    await expect.element(page.getByText("No live data yet")).not.toBeInTheDocument();
    await expect.element(page.getByText(/Start the simulator/)).not.toBeInTheDocument();
  });

  it("opens Layers with trails and homes in a popover, by click or keyboard, and Escape closes it and returns the focus", async () => {
    await renderMap();
    await expect.element(layersButton()).toHaveAttribute("aria-expanded", "false");
    expect(trailMode().elements()).toHaveLength(0);

    (layersButton().element() as HTMLElement).focus();
    await userEvent.keyboard("{Enter}");

    await expect.element(layersButton()).toHaveAttribute("aria-expanded", "true");
    await expect.element(trailMode()).toBeVisible();
    await expect.element(showAllHomes()).toBeVisible();
    await userEvent.keyboard("{Tab}{Escape}");
    await expect.element(trailMode()).not.toBeInTheDocument();
    await expect.element(layersButton()).toHaveFocus();
  });

  it("names only the selected drone, the hovered one, a lost link and a low battery on the map", async () => {
    const { pinia } = await renderMap(
      droneFaketory.build({ id: "d1", name: "Quiet", state: liveStateFaketory.build({ position: at(32.01, 34.8) }) }),
      droneFaketory.build({ id: "d2", name: "Picked", state: liveStateFaketory.build({ position: at(32.02, 34.8) }) }),
      droneFaketory.build({ id: "d3", name: "Lost", state: liveStateFaketory.build({ link: "LOST", position: at(32.03, 34.8) }) }),
      droneFaketory.build({ id: "d4", name: "Weak", state: liveStateFaketory.build({ battery_pct: 12, position: at(32.04, 34.8) }) }),
    );
    await expect.element(fleetMap()).toHaveAttribute("data-marker-count", "4");

    await expect.element(marker("Quiet")).not.toBeVisible();
    await expect.element(marker("Picked")).not.toBeVisible();
    await expect.element(marker("Lost (link lost)")).toBeVisible();
    await expect.element(marker("Weak")).toBeVisible();
    useSelectionStore(pinia).select("d2");
    await expect.element(marker("Picked")).toBeVisible();
    await expect.element(marker("Quiet")).not.toBeVisible();
    // Still in the page, with its position, for tools that read the marker.
    await expect.element(marker("Quiet")).toHaveAttribute("data-lat", "32.01");
  });

  it("names a drone while the pointer is over its marker, and stops when it leaves", async () => {
    await renderMap(
      droneFaketory.build({ id: "d1", name: "Quiet", state: liveStateFaketory.build({ position: at(area.center.lat, area.center.lon) }) }),
    );
    await mapIsReady();
    await expect.element(marker("Quiet")).not.toBeVisible();

    await userEvent.hover(fleetMap()); // the middle of the map, where the marker is
    await expect.element(marker("Quiet")).toBeVisible();
    await userEvent.unhover(fleetMap());

    await expect.element(marker("Quiet")).not.toBeVisible();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme, with Layers and the pick bar open", async (theme) => {
    useTheme(theme);
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }));
    await openLayers();
    useMapPickStore(pinia).startPlacing(3);
    await expect.element(pickBar()).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });

  it("keeps the pick bar inside a 390 px wide map", async () => {
    const { pinia, container } = await renderMap();
    container.style.width = "390px";
    useMapPickStore(pinia).startRoute();

    await expect.element(pickBar()).toBeInTheDocument();
    const map = fleetMap().element().getBoundingClientRect();
    const bar = pickBar().element().getBoundingClientRect();
    expect(bar.left).toBeGreaterThanOrEqual(map.left);
    expect(bar.right).toBeLessThanOrEqual(map.right);
  });

  it("draws a thin see-through line in the drone's colour that grows as the drone moves", async () => {
    const lines = watchLines();
    await renderMap(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2", name: "Drone d2", state: null }));
    await trailPoints(0);

    fakeSocket.push("drone.state", move("d1", 32.07));
    fakeSocket.push("drone.state", move("d1", 32.071));

    await trailPoints(2);
    const [line] = lines.trails();
    expect(lines.trails()).toHaveLength(1); // none for the drone with no position
    expect(line!.options).toMatchObject({ color: token("--accent"), weight: 3, opacity: 0.8, interactive: false });
    fakeSocket.push("drone.state", move("d1", 32.072));
    await trailPoints(3);
    expect(lines.trails()).toEqual([line]);
  });

  it("highlights the trail of the selected drone", async () => {
    const lines = watchLines();
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" }));
    for (const lat of [32.07, 32.071]) {
      fakeSocket.push("drone.state", move("d1", lat, 34.8));
      fakeSocket.push("drone.state", move("d2", lat, 34.81));
    }
    await trailPoints(4);

    useSelectionStore(pinia).select("d2");

    await expect.poll(() => lines.trails().map((line) => line.options.weight).sort()).toEqual([3, 5]);
    const selected = lines.trails().find((line) => line.options.weight === 5)!;
    expect(ends(selected)[0]).toEqual([32.07, 34.81]);
    expect(selected.options.opacity).toBe(0.95);
  });

  it("fades a long trail towards its old end, in joined pieces that hold no more than the stored points", async () => {
    const lines = watchLines();
    await renderMap(droneFaketory.build({ id: "d1" }));
    for (let i = 0; i < 75; i++) fakeSocket.push("drone.state", move("d1", 32.06 + i * 0.0001));
    await trailPoints(75);

    const pieces = () => lines.trails();
    await expect.poll(() => pieces().length).toBe(3);
    const opacities = pieces().map((line) => line.options.opacity!);
    expect(opacities).toEqual([...opacities].sort((x, y) => x - y)); // oldest first, faintest first
    expect(opacities[0]).toBeLessThan(opacities.at(-1)!);
    expect(ends(pieces()[0]!).at(-1)).toEqual(ends(pieces()[1]!)[0]); // no gap at a joint

    // Past the cap the oldest points and then whole pieces go; the number drawn stays the cap.
    for (let i = 75; i < 260; i++) fakeSocket.push("drone.state", move("d1", 32.06 + i * 0.0001));
    await trailPoints(180);
    await expect.poll(() => pieces().reduce((sum, line, n) => sum + ends(line).length - (n > 0 ? 1 : 0), 0)).toBe(180);
    expect(pieces().length).toBeLessThanOrEqual(7);
    expect(ends(pieces()[0]!)[0]![0]).toBeCloseTo(32.06 + 80 * 0.0001, 6);
  });

  it("exposes the active trail mode on the Layers control while the menu is closed", async () => {
    await renderMap();
    await expect.element(layersButton()).toHaveAccessibleName("Layers. All trails");

    await openLayers();
    await userEvent.selectOptions(trailMode(), "selected");
    await userEvent.keyboard("{Escape}");
    await expect.element(layersButton()).toHaveFocus();
    await expect.element(layersButton()).toHaveAccessibleName("Layers. Selected drone’s trail");

    await openLayers();
    await userEvent.selectOptions(trailMode(), "off");
    await userEvent.keyboard("{Escape}");
    await expect.element(layersButton()).toHaveAccessibleName("Layers. Trails off");
    await expect.element(trailMode()).not.toBeInTheDocument();
  });

  it("shows all trails by default, only the selected drone's, or none", async () => {
    const lines = watchLines();
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2" }));
    for (const lat of [32.07, 32.071]) {
      fakeSocket.push("drone.state", move("d1", lat, 34.8));
      fakeSocket.push("drone.state", move("d2", lat, 34.81));
    }
    await openLayers();
    await expect.element(trailMode()).toHaveValue("all");
    await trailPoints(4);

    await userEvent.selectOptions(trailMode(), "selected");
    await trailPoints(0); // nothing is selected yet
    useSelectionStore(pinia).select("d2");
    await trailPoints(2);
    expect(lines.trails().map((line) => ends(line)[0])).toEqual([[32.07, 34.81]]);

    await userEvent.selectOptions(trailMode(), "off");
    await trailPoints(0);
    expect(lines.trails()).toHaveLength(0);
    fakeSocket.push("drone.state", move("d2", 32.072, 34.81)); // still stored while hidden
    await userEvent.selectOptions(trailMode(), "all");
    await trailPoints(5);
  });

  it("remembers the trails choice, and falls back to all for an unknown stored value", async () => {
    const first = sized(await renderComponent(FleetMap));
    await openLayers();
    await userEvent.selectOptions(trailMode(), "selected");
    await expect.poll(() => localStorage.getItem("skyhaul.show-trails")).toBe("selected");
    expect(localStorage.length).toBe(1);
    await first.unmount();

    const second = sized(await renderComponent(FleetMap));
    await openLayers();
    await expect.element(trailMode()).toHaveValue("selected");
    await second.unmount();

    localStorage.setItem("skyhaul.show-trails", "on"); // what the old checkbox saved
    const third = sized(await renderComponent(FleetMap));
    await openLayers();
    await expect.element(trailMode()).toHaveValue("all");
    await third.unmount();

    localStorage.setItem("skyhaul.show-trails", "{broken");
    sized(await renderComponent(FleetMap));
    await openLayers();
    await expect.element(trailMode()).toHaveValue("all");
  });

  it("appends to the lines of 200 moving drones instead of redrawing them", async () => {
    const lines = watchLines();
    const ids = Array.from({ length: 200 }, (_, i) => `d${String(i).padStart(3, "0")}`);
    await renderMap(...ids.map((id) => droneFaketory.build({ id, name: id })));
    const tick = (lat: number) => ids.forEach((id, i) => fakeSocket.push("drone.state", move(id, lat, 34.75 + i * 0.0005)));
    tick(32.07);
    tick(32.071);
    await trailPoints(400);
    const before = lines.trails();
    const append = vi.spyOn(L.Polyline.prototype, "addLatLng");
    const replace = vi.spyOn(L.Polyline.prototype, "setLatLngs");

    tick(32.072);

    await trailPoints(600);
    expect(append).toHaveBeenCalledTimes(200);
    expect(replace).not.toHaveBeenCalled();
    expect(lines.trails()).toEqual(before); // the same 200 line objects
    expect(before).toHaveLength(200);
  });

  it("switches the active target and home to the newly selected aircraft", async () => {
    const lines = watchLines();
    const a = { lat: 32.03, lon: 34.81 };
    const b = { lat: 32.06, lon: 34.82 };
    fakeDb.commands.add(
      commandFaketory.build({ id: "cmd-1", drone_id: "d1", type: "GOTO", status: "ACKED", payload: a as unknown as Command["payload"] }),
      commandFaketory.build({ id: "cmd-2", drone_id: "d2", type: "GOTO", status: "ACKED", payload: b as unknown as Command["payload"] }),
    );
    const { pinia } = await renderMap(
      droneFaketory.build({ id: "d1", home: area.center, state: liveStateFaketory.build({ target: a }) }),
      droneFaketory.build({ id: "d2", name: "Drone d2", home: { lat: 32.07, lon: 34.81 }, state: liveStateFaketory.build({ target: b }) }),
    );
    const selection = useSelectionStore(pinia);
    selection.select("d1");
    await expect.element(goto("Drone d1")).toHaveAttribute("data-lat", "32.03");

    selection.select("d2");

    await expect.element(goto("Drone d2")).toHaveAttribute("data-lat", "32.06");
    await expect.element(goto("Drone d2")).toHaveAttribute("data-testid", "map-active-goto");
    await expect.element(goto("Drone d1")).not.toBeInTheDocument();
    await expect.element(selectedHome("Drone d1")).not.toBeInTheDocument();
    await expect.element(selectedHome("Drone d2")).toBeVisible();
    expect(lines.dashed().map(ends)).toContainEqual([[32, 34.8], [b.lat, b.lon]]);
    expect(lines.dashed().map(ends)).not.toContainEqual([[32, 34.8], [a.lat, a.lon]]);
  });

  it("recovers an active destination after missing the command reply during reconnect", async () => {
    const point = { lat: 32.065, lon: 34.81 };
    const { pinia } = await renderMap(droneFaketory.build({
      id: "d1", state: liveStateFaketory.build({ target: point }),
    }));
    const connection = useConnectionStore(pinia);
    connection.set("live");
    useSelectionStore(pinia).select("d1");
    await expect.poll(() => fakeDb.commands.listed).toEqual(["d1"]);
    const target = goto("Drone d1");
    await expect.element(target).not.toBeInTheDocument();

    connection.set("reconnecting");
    await frame();
    fakeDb.commands.add(commandFaketory.build({
      drone_id: "d1", type: "GOTO", status: "ACKED", payload: point as unknown as Command["payload"],
    }));
    connection.set("live");

    await expect.element(target).toBeVisible();
  });

  it("clears the active destination when telemetry reports arrival", async () => {
    const point = { lat: 32.03, lon: 34.81 };
    fakeDb.commands.add(commandFaketory.build({
      drone_id: "d1", type: "GOTO", status: "ACKED", payload: point as unknown as Command["payload"],
    }));
    const { pinia } = await renderMap(droneFaketory.build({
      id: "d1", state: liveStateFaketory.build({ target: point }),
    }));
    useSelectionStore(pinia).select("d1");
    const target = goto("Drone d1");
    await expect.element(target).toBeVisible();

    fakeSocket.push("drone.state", droneStateEventFaketory.build({
      drone_id: "d1",
      state: liveStateFaketory.build({ ts: new Date().toISOString(), flight_state: "HOVERING", target: null }),
    }));

    await expect.element(target).not.toBeInTheDocument();
  });

  it("shows the selected drone's home with a dashed line to it, and removes both on deselect", async () => {
    const lines = watchLines();
    const { pinia } = await renderMap(
      droneFaketory.build({ id: "d1", home: { lat: 32.08, lon: 34.79 } }),
      droneFaketory.build({ id: "d2", name: "Drone d2" }),
    );
    const selection = useSelectionStore(pinia);
    await expect.element(fleetMap()).toHaveAttribute("data-marker-count", "2");
    await expect.element(selectedHome("Drone d1")).not.toBeInTheDocument();

    selection.select("d1");

    await expect.element(selectedHome("Drone d1")).toBeInTheDocument();
    await expect.element(selectedHome("Drone d2")).not.toBeInTheDocument();
    expect(lines.dashed().map(ends)).toEqual([
      [
        [32.0, 34.8],
        [32.08, 34.79],
      ],
    ]);
    fakeSocket.push("drone.state", move("d1", 32.01));
    await expect.poll(() => ends(lines.dashed()[0]!)[0]).toEqual([32.01, 34.8]);
    selection.select(null);
    await expect.element(selectedHome("Drone d1")).not.toBeInTheDocument();
    expect(lines.dashed()).toHaveLength(0);
  });

  it("shows every drone's home with Show all homes, off by default, and nothing for a drone with no home", async () => {
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2", name: "Drone d2", state: null }));
    // Known only from an event, and the registry does not answer for it: no home.
    fakeSocket.push("drone.state", move("d9", 32.07));
    await expect.element(fleetMap()).toHaveAttribute("data-marker-count", "2");
    await openLayers();
    await expect.element(showAllHomes()).not.toBeChecked();
    expect(page.getByRole("img").elements()).toHaveLength(0);

    await userEvent.click(showAllHomes());

    await expect.element(home("Drone d1")).toBeInTheDocument();
    await expect.element(home("Drone d2")).toBeInTheDocument();
    expect(page.getByRole("img").elements()).toHaveLength(2);
    useSelectionStore(pinia).select("d1");
    await expect.element(selectedHome("Drone d1")).toBeVisible();
    await expect.element(home("Drone d1")).not.toBeInTheDocument();
    await userEvent.click(showAllHomes());
    await expect.element(home("Drone d2")).not.toBeInTheDocument();
    await expect.element(selectedHome("Drone d1")).toBeVisible();
  });

  it("reveals the selected point labels on focus and hover, with altitude in the target name", async () => {
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1", home: area.center }));
    useSelectionStore(pinia).select("d1");
    const house = selectedHome("Drone d1");
    await expect.element(house).toBeVisible();
    useMapPickStore(pinia).setTarget({ lat: 32.065, lon: 34.81, altitude_m: 30 });
    const target = page.getByRole("button", { name: "Go to · Drone d1, 30 m", exact: true });
    await expect.element(target).toBeVisible();
    const homeLabel = page.getByText("Home · Drone d1", { exact: true });
    const altitude = page.getByText("30 m", { exact: true });
    await expect.element(homeLabel).not.toBeVisible();
    await expect.element(altitude).not.toBeVisible();

    (house.element() as HTMLElement).focus();
    await expect.element(homeLabel).toBeVisible();
    await userEvent.keyboard("{Escape}");
    await expect.element(homeLabel).not.toBeVisible();

    await userEvent.hover(target);
    await expect.element(altitude).toBeVisible();
    await userEvent.unhover(target);
    await expect.element(altitude).not.toBeVisible();

    // userEvent does not drive touch pointers in the browser project.
    target.element().dispatchEvent(new PointerEvent("pointerdown", { pointerType: "touch", bubbles: true }));
    await expect.element(altitude).toBeVisible();
  });

  it("names a home in a tooltip on hover, as text", async () => {
    const hostile = "<b>Courier</b>";
    await renderMap(droneFaketory.build({ id: "d1", name: hostile, home: area.center, state: null }));
    await mapIsReady();
    await openLayers();
    await userEvent.click(showAllHomes());
    await userEvent.click(layersButton()); // close the popover: it must not sit over the home
    await expect.element(home(hostile)).toBeInTheDocument();
    await settleCanvas();

    await userEvent.hover(fleetMap()); // the middle of the map, where the home is

    await expect.element(page.getByText(`Home · ${hostile}`, { exact: true })).toBeInTheDocument();
  });

  it("gives a click on a drone to the drone, also where a home icon is under it", async () => {
    const { pinia } = await renderMap(
      droneFaketory.build({
        id: "d1",
        home: area.center,
        state: liveStateFaketory.build({ position: at(area.center.lat, area.center.lon) }),
      }),
      // Its home is added later, at the same spot: it must still stay behind the first drone.
      droneFaketory.build({ id: "d2", name: "Drone d2", home: area.center, state: null }),
    );
    await mapIsReady();
    await openLayers();
    await userEvent.click(showAllHomes());
    await userEvent.click(layersButton());
    await expect.element(home("Drone d2")).toBeInTheDocument();
    await settleCanvas();

    await userEvent.click(fleetMap());

    expect(useSelectionStore(pinia).selectedId).toBe("d1");
  });

  it("recolours trails and the matching home and Go to highlights when the theme changes", async () => {
    const lines = watchLines();
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1" }));
    const theme = useThemeStore(pinia);
    theme.set("dark");
    useSelectionStore(pinia).select("d1");
    await expect.element(selectedHome("Drone d1")).toBeVisible();
    useMapPickStore(pinia).setTarget({ lat: 32.065, lon: 34.81 });
    await expect.element(goto("Drone d1")).toBeVisible();
    fakeSocket.push("drone.state", move("d1", 32.07));
    fakeSocket.push("drone.state", move("d1", 32.071));
    await trailPoints(2);
    const dark = token("--accent");
    expect(lines.dashed().map((line) => line.options.color)).toEqual([dark, dark]);

    theme.set("light");

    const light = token("--accent");
    expect(light).not.toBe(dark);
    await expect.poll(() => lines.trails()[0]!.options.color).toBe(light);
    expect(lines.dashed().map((line) => line.options.color)).toEqual([light, light]);
    const reference = document.createElement("span");
    reference.style.color = light;
    document.body.append(reference);
    expect(getComputedStyle(selectedHome("Drone d1").element()).color).toBe(getComputedStyle(reference).color);
    reference.remove();
    expect(getComputedStyle(goto("Drone d1").element()).color).toBe(getComputedStyle(selectedHome("Drone d1").element()).color);
  });

  it("draws the numbered waypoints of a route, and adds one per click while routing", async () => {
    const { pinia } = await renderMap();
    const mapPick = useMapPickStore(pinia);
    mapPick.startRoute();
    await expect.element(pickBar()).toMatchTextContent("Add waypoints");
    await userEvent.click(page.getByRole("button", { name: "Use map centre" }));
    expect(mapPick.waypoint?.lat).toBeCloseTo(area.center.lat, 3);
    const first = mapPick.waypoint;

    await userEvent.click(fleetMap(), { position: { x: 150, y: 120 } });

    expect(mapPick.waypoint).not.toEqual(first);
    expect(mapPick.routing).toBe(true);
    expect(mapPick.target).toBeNull();
    mapPick.setRoute({ points: [{ lat: 32, lon: 34.8 }, { lat: 32.01, lon: 34.81 }], current: 1 });
    await expect.element(page.getByTestId("map-waypoint-label-2")).toHaveAttribute("data-current", "true");
    await expect.element(page.getByTestId("map-waypoint-label-1")).toHaveAttribute("data-lat", "32");

    await userEvent.click(page.getByRole("button", { name: "Done" }));
    mapPick.setRoute(null);

    await expect.element(page.getByTestId("map-waypoint-label-1")).not.toBeInTheDocument();
    expect(mapPick.active).toBe(false);
  });

  it("picks a point for SkyhaulAI inside the demo area and draws it as a map pin", async () => {
    const { pinia } = await renderMap();
    await mapIsReady();
    const pick = useMapPickStore(pinia);
    const banner = pickBar();

    pick.startPin();
    await expect.element(banner).toMatchTextContent("Pick a point for SkyhaulAI");
    pick.pick(area.bounds.lat_max + 1, area.center.lon);
    await expect.element(page.getByRole("alert")).toHaveTextContent("Pick a point inside the demo area");
    await userEvent.click(fleetMap()); // the middle of the map, inside the area

    await expect.element(banner).not.toBeInTheDocument();
    const label = page.getByText("Map pin", { exact: true });
    await expect.element(label).toBeInTheDocument();
    expect(Number(label.element().getAttribute("data-lat"))).toBeCloseTo(pick.pin?.lat ?? 0, 6);
    expect(pick.picked).toBeNull();
    pick.clearPin();
    await expect.element(label).not.toBeInTheDocument();
  });

  // Issue 425: Leaflet 1.9's canvas forgets a queued redraw when the pan that removing the map stops redraws at
  // once; that frame then drew on a canvas the removal had already taken away.
  it("leaves no canvas redraw behind when it is removed while panning to a new dashed line", async () => {
    const errors: string[] = [];
    const recordError = (event: ErrorEvent) => errors.push(event.message);
    window.addEventListener("error", recordError);
    onTestFinished(() => window.removeEventListener("error", recordError));
    const { pinia, unmount } = await renderMap(
      droneFaketory.build({ id: "d1", home: { lat: 32.08, lon: 34.79 }, state: liveStateFaketory.build({ position: at(32.0, 34.7) }) }),
    );
    await mapIsReady();

    useSelectionStore(pinia).select("d1", { centre: true }); // an animated pan, and the dashed line to its home
    await nextTick();
    await unmount(); // removes the map at once, in the same tick as the pan; only then awaits
    await settleCanvas();

    expect(errors).toEqual([]);
  });

  it("centres a drone picked in the list once, animated, at the same zoom, without turning on Follow", async () => {
    const { pinia } = await renderMap(
      droneFaketory.build({ id: "d1", state: liveStateFaketory.build({ position: at(32.0, 34.8) }) }),
      droneFaketory.build({ id: "d2", name: "Bravo", state: liveStateFaketory.build({ position: at(32.05, 34.85) }) }),
    );
    await expect.element(marker("Bravo")).toBeInTheDocument();
    const selection = useSelectionStore(pinia);
    const pan = vi.spyOn(L.Map.prototype, "panTo");
    const zoomed = vi.spyOn(L.Map.prototype, "setZoom");
    pan.mockClear();

    selection.select("d2", { centre: true });

    await vi.waitFor(() => expect(pan).toHaveBeenCalledTimes(1));
    expect(pan).toHaveBeenCalledWith([32.05, 34.85], { animate: true });
    expect(zoomed).not.toHaveBeenCalled();
    expect(selection.follow).toBe(false);
  });

  it("does not move the map for a marker selection, a drone with no position, or while picking", async () => {
    const { pinia } = await renderMap(
      droneFaketory.build({ id: "d1", name: "Alpha", state: liveStateFaketory.build({ position: at(area.center.lat, area.center.lon) }) }),
      droneFaketory.build({ id: "d2", name: "Unplaced", state: liveStateFaketory.build({ position: null }) }),
    );
    await expect.element(marker("Alpha")).toBeInTheDocument();
    const selection = useSelectionStore(pinia);
    const pan = vi.spyOn(L.Map.prototype, "panTo");
    pan.mockClear();

    await userEvent.click(fleetMap()); // a real click on Alpha's marker, in the middle of the fitted map
    await expect.element(marker("Alpha")).toHaveAttribute("data-selected", "true");
    selection.select("d2", { centre: true });
    useMapPickStore(pinia).start();
    selection.select("d1", { centre: true });
    await settleCanvas();

    expect(pan).not.toHaveBeenCalled();
  });

  it("centres without animation when the user asks for reduced motion", async () => {
    // Vitest's browser page cannot emulate a media feature, so the query's answer is stubbed for this one test.
    const real = window.matchMedia.bind(window);
    vi.spyOn(window, "matchMedia").mockImplementation((query) =>
      query === "(prefers-reduced-motion: reduce)" ? { ...real(query), matches: true, addEventListener() {}, removeEventListener() {} } : real(query));
    const { pinia } = await renderMap(droneFaketory.build({ id: "d1", name: "Alpha", state: liveStateFaketory.build({ position: at(32.0, 34.8) }) }));
    await expect.element(marker("Alpha")).toBeInTheDocument();
    const pan = vi.spyOn(L.Map.prototype, "panTo");
    pan.mockClear();

    useSelectionStore(pinia).select("d1", { centre: true });

    await vi.waitFor(() => expect(pan).toHaveBeenCalledWith([32.0, 34.8], { animate: false }));
  });
});
