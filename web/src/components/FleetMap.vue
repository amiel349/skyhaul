<script setup lang="ts">
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import area from "../../../contracts/geo/demo-area.v1.json";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useSelectionStore } from "../stores/selection";
import { token, useThemeStore } from "../theme/theme";
import AppButton from "./AppButton.vue";
import AppSelect from "./AppSelect.vue";
import { createHomeLayer } from "./homeLayer";
import { createRouteLayer } from "./routeLayer";
import { markerLook } from "./markerStyle";
import { DEFAULT_ATTRIBUTION, tileUrlFor } from "./tiles";
import { createTrailLayer, type TrailMode } from "./trailLayer";

/** A UI preference and nothing else. "on" and any unknown value (older versions) mean all. */
const TRAILS_KEY = "skyhaul.show-trails";
const TRAIL_OPTIONS = [
  { value: "all", label: "All trails" },
  { value: "selected", label: "Selected drone's trail" },
  { value: "off", label: "No trails" },
];

function readTrailMode(): TrailMode {
  try {
    const stored = localStorage.getItem(TRAILS_KEY);
    return stored === "off" || stored === "selected" ? stored : "all";
  } catch {
    return "all"; // storage blocked: the choice lasts for this page only
  }
}

function tileUrl(): string | undefined {
  return tileUrlFor(theme.resolved, import.meta.env.MODE, import.meta.env.VITE_TILE_URL);
}

const fleet = useFleetStore();
const selection = useSelectionStore();
const mapPick = useMapPickStore();
const theme = useThemeStore();
const container = ref<HTMLElement | null>(null);
const markerCount = ref(0);
const trailPointCount = ref(0);
const trailMode = ref<TrailMode>(readTrailMode());
const showAllHomes = ref(false);
const center = ref({ ...area.center });
const zoom = ref(0);
// Drones are registered but none has reported a position: the map is empty for a reason worth saying.
const noLiveData = computed(
  () => fleet.loaded.done && fleet.list.length > 0 && fleet.list.every((drone) => !drone.state?.position),
);
const devHint = import.meta.env.DEV;
const tileUrlAttr = computed(() => tileUrl() ?? "");
const tools = ref<HTMLElement | null>(null);

let map: L.Map | null = null;
let tiles: L.TileLayer | null = null;
let sizeObserver: ResizeObserver | null = null;
const markers = new Map<string, L.CircleMarker>();
let targetMarker: L.CircleMarker | null = null;
let pinMarker: L.CircleMarker | null = null;
let placementLayer: L.LayerGroup | null = null;
let trailLayer: ReturnType<typeof createTrailLayer> | null = null;
let homeLayer: ReturnType<typeof createHomeLayer> | null = null;
let routeLayer: ReturnType<typeof createRouteLayer> | null = null;
/**
 * The map opens on the demo area and keeps fitting it while its box settles (fonts, saved panel
 * sizes, the window) until the dispatcher takes over: a drag, a zoom, a click or Follow. Fitting only
 * once would fit a half-laid-out box and leave a view that is far too wide.
 */
let userMoved = false;

function takeOver(): void {
  userMoved = true;
}

function fitArea(): void {
  if (!map || userMoved) return;
  map.invalidateSize();
  const size = map.getSize();
  if (size.x === 0 || size.y === 0) return; // not laid out yet; the resize observer calls again
  map.fitBounds(
    [
      [area.bounds.lat_min, area.bounds.lon_min],
      [area.bounds.lat_max, area.bounds.lon_max],
    ],
    { padding: [16, 16], animate: false },
  );
}

function labelNode(
  id: string,
  text: string,
  lost: boolean,
  lat: number,
  lon: number,
  selected: boolean,
): HTMLElement {
  // Text node, never an HTML string: drone names are untrusted.
  const span = document.createElement("span");
  span.textContent = text;
  span.dataset.testid = `fleet-marker-label-${id}`;
  span.dataset.link = lost ? "LOST" : "UP";
  span.dataset.lat = String(lat);
  span.dataset.lon = String(lon);
  span.dataset.selected = String(selected);
  return span;
}

/** What is drawn for each marker, so a change is applied only when something differs. */
const drawn = new Map<string, string>();
/** The followed position the map was last centred on; cleared when Follow is off. */
let centredOn = "";

function sync(force = false): void {
  if (!map) return;
  const seen = new Set<string>();
  if (!(selection.follow && selection.selectedId)) centredOn = "";
  for (const drone of fleet.list) {
    const position = drone.state?.position;
    if (!position) continue; // not drawn until it has a position
    seen.add(drone.id);
    const selected = selection.selectedId === drone.id;
    const look = markerLook(drone, selected);
    const at = L.latLng(position.lat, position.lon);
    const signature = `${position.lat}|${position.lon}|${look.label}|${look.lost}|${selected}`;
    const label = (): HTMLElement =>
      labelNode(drone.id, look.label, look.lost, position.lat, position.lon, selected);
    const existing = markers.get(drone.id);
    if (existing) {
      if (force || drawn.get(drone.id) !== signature) {
        existing.setLatLng(at);
        existing.setStyle(look.path);
        existing.setRadius(look.radius);
        existing.setTooltipContent(label());
        existing.getTooltip()?.getElement()?.classList.toggle("is-selected", selected);
        if (selected) existing.bringToFront();
        drawn.set(drone.id, signature);
      }
      // Follow is paused while picking, so the map does not move under the click; it resumes after.
      if (selected && selection.follow && !mapPick.active) {
        const key = `${drone.id}|${position.lat}|${position.lon}`;
        if (key !== centredOn) {
          centredOn = key;
          takeOver(); // Follow is the dispatcher choosing the view
          map.panTo(at, { animate: false });
        }
      }
    } else {
      const marker = L.circleMarker(at, { radius: look.radius, ...look.path }).addTo(map);
      marker.bindTooltip(label(), {
        permanent: true,
        direction: "right",
        offset: [10, 0],
        className: "drone-tag",
      });
      // While picking, a click on a drone is a pick: the click bubbles to the map, the drone is not selected.
      marker.on("click", () => {
        if (!mapPick.active) selection.select(drone.id);
      });
      markers.set(drone.id, marker);
      drawn.set(drone.id, signature);
    }
  }
  for (const [id, marker] of markers) {
    if (!seen.has(id)) {
      marker.remove();
      markers.delete(id);
      drawn.delete(id);
    }
  }
  markerCount.value = markers.size;
  syncOverlays();
}

function syncOverlays(): void {
  trailPointCount.value = trailLayer?.sync(fleet.list, fleet.trails, selection.selectedId, trailMode.value) ?? 0;
  homeLayer?.sync(fleet.list, selection.selectedId, showAllHomes.value);
}

function syncRoute(): void {
  routeLayer?.sync(mapPick.route, token("--accent"));
}

/**
 * Trails, homes and the mission route get panes under the overlay pane, where the drone markers are drawn: they are
 * always below the drones, and the drones' canvas on top takes every pointer event.
 */
function createOverlayLayers(target: L.Map): void {
  const pane = (name: string, zIndex: number): void => {
    const element = target.createPane(name);
    element.style.zIndex = String(zIndex);
    element.style.pointerEvents = "none";
  };
  pane("trails", 390);
  pane("homes", 395);
  pane("route", 397);
  routeLayer = createRouteLayer(target, L.canvas({ pane: "route" }));
  const lineRenderer = L.canvas({ pane: "trails" });
  trailLayer = createTrailLayer(target, lineRenderer);
  homeLayer = createHomeLayer(target, { iconPane: "homes", lineRenderer });
}

/** The GoTo target marker: drawn while the store holds a target, with its position as data attributes. */
function syncTarget(): void {
  if (!map) return;
  const point = mapPick.target;
  if (!point) {
    targetMarker?.remove();
    targetMarker = null;
    return;
  }
  const at = L.latLng(point.lat, point.lon);
  const label = document.createElement("span");
  label.textContent = "Target";
  label.dataset.testid = "map-target-label";
  label.dataset.lat = String(point.lat);
  label.dataset.lon = String(point.lon);
  if (targetMarker) {
    targetMarker.setLatLng(at);
    targetMarker.setTooltipContent(label);
    return;
  }
  targetMarker = L.circleMarker(at, {
    radius: 7,
    color: "#ffffff",
    weight: 2,
    fillColor: "#e5484d",
    fillOpacity: 1,
    interactive: false, // a click on the target goes to the map, so it can be picked again
  }).addTo(map);
  targetMarker.bindTooltip(label, { permanent: true, direction: "top", offset: [0, -8], className: "drone-tag" });
}

/** The point picked for the next SkyhaulAI message, while it is pending. */
function syncPin(): void {
  if (!map) return;
  pinMarker?.remove();
  pinMarker = null;
  const point = mapPick.pin;
  if (!point) return;
  const label = document.createElement("span");
  label.textContent = "Map pin";
  label.dataset.testid = "map-pin-label";
  label.dataset.lat = String(point.lat);
  label.dataset.lon = String(point.lon);
  pinMarker = L.circleMarker([point.lat, point.lon], {
    radius: 7,
    color: "#ffffff",
    weight: 2,
    fillColor: token("--accent"),
    fillOpacity: 1,
    interactive: false,
  }).addTo(map);
  pinMarker.bindTooltip(label, { permanent: true, direction: "top", offset: [0, -8], className: "drone-tag" });
}

/**
 * The start points of a new simulation, numbered in drone order, and while placing them the outline of
 * the demo area, which they must be inside.
 */
function syncPlacement(): void {
  if (!map) return;
  placementLayer ??= L.layerGroup().addTo(map);
  placementLayer.clearLayers();
  if (mapPick.placing || mapPick.pinning) {
    L.rectangle(
      [
        [area.bounds.lat_min, area.bounds.lon_min],
        [area.bounds.lat_max, area.bounds.lon_max],
      ],
      { color: token("--accent"), weight: 1, dashArray: "6 6", fill: false, interactive: false },
    ).addTo(placementLayer);
  }
  mapPick.positions.forEach((point, index) => {
    const label = document.createElement("span");
    label.textContent = String(index + 1);
    label.dataset.testid = `map-position-label-${index + 1}`;
    label.dataset.lat = String(point.lat);
    label.dataset.lon = String(point.lon);
    L.circleMarker([point.lat, point.lon], {
      radius: 6,
      color: "#ffffff",
      weight: 2,
      fillColor: token("--accent"),
      fillOpacity: 1,
      interactive: false,
    })
      .bindTooltip(label, { permanent: true, direction: "top", offset: [0, -8], className: "drone-tag" })
      .addTo(placementLayer as L.LayerGroup);
  });
}

/** The keyboard way to place a point: pan the map with the arrow keys, then take its centre. */
function placeAtCentre(): void {
  const at = map?.getCenter();
  if (at) mapPick.pick(at.lat, at.lng);
}

/** The dialog stepped aside for the map: put the keyboard on the pick controls. */
async function focusPlacement(): Promise<void> {
  await nextTick();
  tools.value?.querySelector("button")?.focus();
}

function onEscape(event: KeyboardEvent): void {
  if (event.key === "Escape") mapPick.cancel();
}

function applyTiles(): void {
  if (!map) return;
  const url = tileUrl();
  if (!url) return;
  if (tiles) tiles.setUrl(url);
  else tiles = L.tileLayer(url, { maxZoom: 19 }).addTo(map);
}

onMounted(() => {
  if (!container.value) return;
  map = L.map(container.value, {
    renderer: L.canvas(),
    center: [area.center.lat, area.center.lon],
    zoom: 13,
    attributionControl: false,
    // A zoom animation ends in a timer; a test that unmounts mid-zoom would let it fire on a removed map.
    zoomAnimation: import.meta.env.MODE !== "test",
  });
  const attribution = import.meta.env.VITE_TILE_URL
    ? (import.meta.env.VITE_TILE_ATTRIBUTION ?? "")
    : DEFAULT_ATTRIBUTION;
  if (import.meta.env.MODE !== "test") {
    L.control.attribution({ prefix: false }).addAttribution(attribution).addTo(map);
  }
  applyTiles();
  createOverlayLayers(map);
  // Leaflet fires `click` only for a real click: after a drag it does not, so a drag never picks.
  map.on("click", (event: L.LeafletMouseEvent) => {
    if (mapPick.active) mapPick.pick(event.latlng.lat, event.latlng.lng);
  });
  syncTarget();
  syncPin();
  syncPlacement();
  syncRoute();
  // The map may be opened for placing (from a screen with no fleet).
  if (mapPick.active) window.addEventListener("keydown", onEscape);
  if (mapPick.placing) void focusPlacement();
  // Dragging the map by hand is the dispatcher taking over: Follow turns off.
  map.on("dragstart", () => selection.setFollow(false));
  map.on("move", () => {
    const c = map?.getCenter();
    if (c) center.value = { lat: c.lat, lon: c.lng };
    if (map) zoom.value = map.getZoom();
  });
  // Any hand on the map (mouse, touch, wheel, keys, the zoom buttons) ends the automatic fit.
  for (const type of ["pointerdown", "wheel", "keydown"]) container.value.addEventListener(type, takeOver, { passive: true });
  fitArea();
  sync();
  // The card can be resized by the splitters; Leaflet only needs to re-measure, not redraw.
  if (typeof ResizeObserver !== "undefined") {
    sizeObserver = new ResizeObserver(() => {
      map?.invalidateSize();
      fitArea();
    });
    sizeObserver.observe(container.value);
  }
});

// One pass over the drones per change; only moved markers are touched, the map is not rebuilt.
watch(() => fleet.list, () => sync(), { flush: "post" });
watch(() => selection.selectedId, () => sync(), { flush: "post" });
watch(() => selection.follow, () => sync(), { flush: "post" }); // turning Follow on centres at once
watch(() => mapPick.target, () => syncTarget(), { flush: "post" });
watch(() => mapPick.route, () => syncRoute(), { flush: "post" });
watch(() => mapPick.pin, () => syncPin(), { flush: "post" });
watch(() => [mapPick.positions, mapPick.placing, mapPick.pinning] as const, () => syncPlacement(), { flush: "post" });
watch(() => mapPick.placing, (on) => {
  if (on) void focusPlacement();
}, { flush: "post" });
watch(showAllHomes, () => syncOverlays(), { flush: "post" });
watch(trailMode, (mode) => {
  try {
    localStorage.setItem(TRAILS_KEY, mode);
  } catch {
    // Not saved; the choice still applies for this visit.
  }
  syncOverlays();
}, { flush: "post" });
watch(() => mapPick.active, (on) => {
  if (on) window.addEventListener("keydown", onEscape);
  else window.removeEventListener("keydown", onEscape);
  sync(); // Follow resumes when pick mode ends
}, { flush: "post" });
// A theme switch changes the CSS tokens; the canvas has to be told to redraw with the new values.
watch(
  () => theme.resolved,
  () => {
    applyTiles();
    sync(true);
    syncPin();
    syncPlacement();
    syncRoute();
  },
  { flush: "post" },
);

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onEscape);
  targetMarker = null;
  pinMarker = null;
  placementLayer = null;
  trailLayer = null;
  homeLayer = null;
  routeLayer = null;
  sizeObserver?.disconnect();
  sizeObserver = null;
  map?.remove();
  map = null;
  userMoved = false;
  tiles = null;
  markers.clear();
  drawn.clear();
});
</script>

<template>
  <section
    class="wrap"
    aria-labelledby="map-heading"
  >
    <header class="head">
      <h2 id="map-heading">
        Live map
      </h2>
      <AppSelect
        class="trail-mode"
        label="Trails"
        hide-label
        :model-value="trailMode"
        :options="TRAIL_OPTIONS"
        data-testid="map-trail-mode"
        @update:model-value="trailMode = $event as TrailMode"
      />
      <label class="toggle">
        <input
          v-model="showAllHomes"
          type="checkbox"
          data-testid="map-show-homes"
        >
        Show all homes
      </label>
    </header>
    <div class="stage">
      <div
        ref="container"
        class="map"
        :class="{ picking: mapPick.active }"
        role="region"
        aria-label="Fleet map"
        data-testid="fleet-map"
        :data-marker-count="markerCount"
        :data-trail-points="trailPointCount"
        :data-center-lat="center.lat.toFixed(5)"
        :data-center-lon="center.lon.toFixed(5)"
        :data-zoom="zoom"
        :data-tile-url="tileUrlAttr"
      />
      <div
        ref="tools"
        class="tools"
      >
        <p
          v-if="mapPick.routing"
          class="banner"
          role="status"
          data-testid="map-route-banner"
        >
          <span>Click the map to add waypoints. Esc finishes.</span>
          <AppButton
            size="sm"
            data-testid="map-route-centre"
            @click="placeAtCentre"
          >
            Add map centre
          </AppButton>
          <AppButton
            size="sm"
            data-testid="map-route-done"
            @click="mapPick.endRoute()"
          >
            Done
          </AppButton>
        </p>
        <p
          v-if="mapPick.placing"
          class="banner"
          role="status"
          data-testid="map-place-banner"
        >
          <span>Click the map to place drone {{ mapPick.positions.length + 1 }} of {{ mapPick.wanted }}. Esc cancels.</span>
          <AppButton
            size="sm"
            data-testid="map-place-centre"
            @click="placeAtCentre"
          >
            Place at map centre
          </AppButton>
          <AppButton
            size="sm"
            data-testid="map-place-cancel"
            @click="mapPick.cancel()"
          >
            Cancel
          </AppButton>
        </p>
        <p
          v-if="mapPick.pinning"
          class="banner"
          role="status"
          data-testid="map-pin-banner"
        >
          <span>Click the map to pick a point for SkyhaulAI. Esc cancels.</span>
          <AppButton
            size="sm"
            data-testid="map-pin-cancel"
            @click="mapPick.cancel()"
          >
            Cancel
          </AppButton>
        </p>
        <p
          v-if="(mapPick.placing || mapPick.pinning) && mapPick.refused"
          class="banner warn"
          role="alert"
          data-testid="map-place-refused"
        >
          Pick a point inside the demo area
        </p>
        <p
          v-else-if="mapPick.targeting"
          class="banner"
          role="status"
          data-testid="map-pick-banner"
        >
          <span>Click the map to set the target. Esc cancels.</span>
          <AppButton
            size="sm"
            data-testid="map-pick-cancel"
            @click="mapPick.cancel()"
          >
            Cancel
          </AppButton>
        </p>
        <p
          v-if="mapPick.outsideArea"
          class="banner warn"
          role="status"
          data-testid="map-target-outside-area"
        >
          Outside the demo area, the drone may refuse it
        </p>
      </div>
      <div
        v-if="noLiveData"
        class="notice"
        role="status"
        data-testid="map-no-live-data"
      >
        <strong>No live data yet</strong>
        <span
          v-if="devHint"
          class="mono"
        >Start the simulator: make sim, then make seed</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.wrap {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  overflow: hidden;
}
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 14px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--line);
}
h2 {
  margin: 0 auto 0 0;
  font-size: var(--text-xs);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
}
.toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  cursor: pointer;
}
.toggle input {
  margin: 0;
  accent-color: var(--accent);
}
.trail-mode {
  min-width: 190px;
}
.stage {
  position: relative;
  flex: 1;
  min-height: 0;
}
.map {
  position: absolute;
  inset: 0;
}
.map.picking,
.map.picking :deep(*) {
  cursor: crosshair !important;
}
.tools {
  position: absolute;
  bottom: 14px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 1100;
  /* One line where there is room: without it the box is at most half the map wide (it starts at 50%). */
  width: max-content;
  max-width: calc(100% - 24px);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  pointer-events: none;
}
.banner {
  margin: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 6px 10px;
  padding: 6px 10px;
  font-size: var(--text-xs);
  color: var(--ink);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  pointer-events: auto;
}
.banner.warn {
  color: var(--warn);
  border-color: var(--warn);
}
.notice {
  position: absolute;
  top: 10px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 1100;
  max-width: calc(100% - 24px);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 8px 14px;
  text-align: center;
  color: var(--ink);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  pointer-events: none;
}
.mono {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--muted);
}
</style>
