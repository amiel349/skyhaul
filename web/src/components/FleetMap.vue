<script setup lang="ts">
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { computed, onBeforeUnmount, onMounted, ref, shallowReactive, useId, watch } from "vue";
import area from "../../../contracts/geo/demo-area.v1.json";
import { automatically } from "../api/client";
import { activeGoto, latestAcceptedMovement, reportedGotoCandidate } from "../commands/activeGoto";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useEtaStore } from "../stores/eta";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useMediaQuery } from "../layout/useMediaQuery";
import { useSelectionStore } from "../stores/selection";
import { token, useThemeStore } from "../theme/theme";
import AppIcon from "./AppIcon.vue";
import AppTooltip from "./AppTooltip.vue";
import AppSelect from "./AppSelect.vue";
import IconButton from "./IconButton.vue";
import MapPickBar from "./MapPickBar.vue";
import { createHomeLayer } from "./homeLayer";
import { markerLook } from "./markerStyle";
import { createRouteLayer } from "./routeLayer";
import { createSelectedPoint } from "./selectedPoint";
import { LOW_BATTERY_PCT } from "./status";
import { DEFAULT_ATTRIBUTION, tileUrlFor } from "./tiles";
import { createTrailLayer, type TrailMode } from "./trailLayer";
import { usePopover } from "./usePopover";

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
const reducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
const commands = useCommandsStore();
const connection = useConnectionStore();
const eta = useEtaStore();
const selectedDrone = computed(() => selection.selectedId ? fleet.drones.get(selection.selectedId) : undefined);
const selectedState = computed(() => selectedDrone.value?.state);
const targetKey = computed(() => {
  const point = reportedGotoCandidate(selectedState.value);
  return point ? `${point.lat},${point.lon}` : null;
});
watch(
  [() => selection.selectedId, targetKey, () => connection.status],
  ([id, point, status], _, onCleanup) => {
    if (!id || !point || status === "reconnecting") return;
    let current = true;
    onCleanup(() => { current = false; });
    void automatically(() => commands.loadMovement(id, () => current));
  },
  { immediate: true },
);

const flightTarget = computed(() => {
  if (!selection.selectedId) return null;
  const point = activeGoto(selectedState.value, commands.forDrone(selection.selectedId));
  const draft = mapPick.target;
  if (point && draft?.lat === point.lat && draft.lon === point.lon) return null;
  return point;
});
const pointHosts = shallowReactive<{ home?: HTMLElement; draft?: HTMLElement; flight?: HTMLElement }>({});
const selectedPoints = computed(() => {
  const drone = selectedDrone.value;
  if (!drone) return [];
  const etaText = eta.forDrone(drone.id);
  const altitude = latestAcceptedMovement(commands.forDrone(drone.id))?.payload.altitude_m;
  return [
    { key: "home", host: pointHosts.home, point: drone.home, icon: "home", title: "Home", testid: "map-selected-home",
      details: drone.state?.flight_state === "RETURNING" && etaText ? `ETA ${etaText}` : "" },
    { key: "draft", host: pointHosts.draft, point: mapPick.target, icon: "target", title: "Go to", testid: "map-target-label",
      details: mapPick.target?.altitude_m != null ? `${mapPick.target.altitude_m} m` : "" },
    { key: "flight", host: pointHosts.flight, point: flightTarget.value, icon: "target", title: "Go to", testid: "map-active-goto",
      details: [typeof altitude === "number" ? `${altitude} m` : "", etaText ? `ETA ${etaText}` : ""].filter(Boolean).join(" · ") },
  ] as const;
});
const theme = useThemeStore();
const container = ref<HTMLElement | null>(null);
const markerCount = ref(0);
const trailPointCount = ref(0);
const trailMode = ref<TrailMode>(readTrailMode());
const TRAIL_LABELS: Record<TrailMode, string> = {
  all: "Layers. All trails",
  selected: "Layers. Selected drone’s trail",
  off: "Layers. Trails off",
};
const showAllHomes = ref(false);
const center = ref({ ...area.center });
const zoom = ref(0);
const tileUrlAttr = computed(() => tileUrl() ?? "");

// The Layers button holds what is rarely changed: trails and homes.
const layersRoot = ref<HTMLElement | null>(null);
const layersButton = ref<InstanceType<typeof IconButton> | null>(null);
const layers = usePopover(layersRoot, () => layersButton.value?.focus());
const layersId = useId();

let map: L.Map | null = null;
let tiles: L.TileLayer | null = null;
let sizeObserver: ResizeObserver | null = null;
const markers = new Map<string, L.CircleMarker>();
let homePoint: ReturnType<typeof createSelectedPoint> | null = null;
let draftPoint: ReturnType<typeof createSelectedPoint> | null = null;
let flightPoint: ReturnType<typeof createSelectedPoint> | null = null;
let pinMarker: L.CircleMarker | null = null;
let placementLayer: L.LayerGroup | null = null;
let trailLayer: ReturnType<typeof createTrailLayer> | null = null;
let homeLayer: ReturnType<typeof createHomeLayer> | null = null;
let routeLayer: ReturnType<typeof createRouteLayer> | null = null;
// The casts: L.Canvas.extend is typed as a plain Class, and @types/leaflet leaves out Leaflet 1.9's own
// _redraw and _redrawRequest. The new test in FleetMap.test.ts fails if a Leaflet upgrade renames them.
type CanvasInternals = { _redrawRequest?: number | null; _redraw(): void };
const leafletRedraw = (L.Canvas.prototype as unknown as CanvasInternals)._redraw;
/** Leaflet 1.9's canvas, except that a redraw also cancels the frame it had queued (issue 425). Leaflet's own redraws
 * at once on a moveend and only forgets that frame, so removing the map cannot cancel it, and it then draws on a
 * canvas the removal took away. With nothing forgotten, the removal cancels whatever is still queued. */
const CleanCanvas = L.Canvas.extend({
  _redraw(this: CanvasInternals): void {
    if (this._redrawRequest) L.Util.cancelAnimFrame(this._redrawRequest);
    leafletRedraw.call(this);
  },
}) as unknown as new (options?: L.RendererOptions) => L.Canvas;
const canvas = (options?: L.RendererOptions): L.Canvas => new CleanCanvas(options);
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

function resizeMap(): void {
  if (!map) return;
  const before = map.getSize();
  const marker = selection.selectedId ? markers.get(selection.selectedId) : undefined;
  const position = marker?.getLatLng();
  const wasVisible = position && map.getBounds().contains(position);
  map.invalidateSize();
  fitArea();

  const after = map.getSize();
  if (!position || !wasVisible || after.y >= before.y || mapPick.active) return;
  // Retain the visible aircraft and its label when the tray takes space at the bottom.
  const label = marker?.getTooltip()?.getElement();
  const attribution = map.attributionControl?.getContainer();
  const right = (label?.offsetWidth ?? 0) + 16;
  const bottom = (attribution?.offsetHeight ?? 0) + (label?.offsetHeight ?? 0) / 2 + 8;
  map.panInside(position, {
    paddingTopLeft: [16, 16],
    paddingBottomRight: [Math.min(right, after.x / 2), Math.min(bottom, after.y / 2)],
    animate: false,
  });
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

/**
 * A name is drawn only where it helps: the selected drone, the one under the pointer, a lost link and a low
 * battery. The rest are on hover. The label stays in the DOM, hidden, so the marker keeps its data attributes.
 */
const hovered = new Set<string>();
function labelShown(drone: { state?: { link?: string; battery_pct?: number | null } | null }, selected: boolean, id: string): boolean {
  const battery = drone.state?.battery_pct;
  return selected || hovered.has(id) || drone.state?.link === "LOST" || (battery != null && battery < LOW_BATTERY_PCT);
}
function showLabel(id: string, shown: boolean): void {
  markers.get(id)?.getTooltip()?.getElement()?.classList.toggle("is-hidden", !shown);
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
    const shown = labelShown(drone, selected, drone.id);
    const signature = `${position.lat}|${position.lon}|${look.label}|${look.lost}|${selected}|${shown}`;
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
        showLabel(drone.id, shown);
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
      marker.getTooltip()?.getElement()?.classList.toggle("is-selected", selected);
      showLabel(drone.id, shown);
      marker.on("mouseover", () => {
        hovered.add(drone.id);
        showLabel(drone.id, true);
      });
      marker.on("mouseout", () => {
        hovered.delete(drone.id);
        const known = fleet.drones.get(drone.id);
        showLabel(drone.id, known ? labelShown(known, selection.selectedId === drone.id, drone.id) : false);
      });
    }
  }
  for (const [id, marker] of markers) {
    if (!seen.has(id)) {
      marker.remove();
      markers.delete(id);
      drawn.delete(id);
      hovered.delete(id);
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
 * The overlay panes sit below the drones so the drones’ canvas stays on top and takes pointer events.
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
  pane("selected-lines", 398);
  pane("selected-points", 410);
  routeLayer = createRouteLayer(target, canvas({ pane: "route" }));
  const lineRenderer = canvas({ pane: "trails" });
  trailLayer = createTrailLayer(target, lineRenderer);
  homeLayer = createHomeLayer(target, "homes");
  const selectedLineRenderer = canvas({ pane: "selected-lines" });
  homePoint = createSelectedPoint(target, selectedLineRenderer);
  draftPoint = createSelectedPoint(target, selectedLineRenderer);
  flightPoint = createSelectedPoint(target, selectedLineRenderer);
}

function syncSelectedPoints(): void {
  const drone = selectedDrone.value;
  pointHosts.home = homePoint?.sync(drone, drone?.home);
  pointHosts.draft = draftPoint?.sync(drone, mapPick.target);
  pointHosts.flight = flightPoint?.sync(drone, flightTarget.value);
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

function applyTiles(): void {
  if (!map) return;
  const url = tileUrl();
  if (!url) return;
  if (tiles) tiles.setUrl(url);
  else tiles = L.tileLayer(url, { maxZoom: 19 }).addTo(map);
}

onMounted(() => {
  if (!container.value) return;
  const savedView = selection.viewport;
  userMoved = savedView !== null;
  map = L.map(container.value, {
    renderer: canvas(),
    center: savedView ? [savedView.lat, savedView.lon] : [area.center.lat, area.center.lon],
    zoom: savedView?.zoom ?? 13,
    attributionControl: false,
    // A zoom animation ends in a timer; a test that unmounts mid-zoom would let it fire on a removed map.
    zoomAnimation: import.meta.env.MODE !== "test",
  });
  const attribution = import.meta.env.VITE_TILE_URL
    ? (import.meta.env.VITE_TILE_ATTRIBUTION ?? "")
    : DEFAULT_ATTRIBUTION;
  if (import.meta.env.MODE !== "test") {
    map.attributionControl = L.control.attribution({ prefix: false }).addAttribution(attribution).addTo(map);
  }
  applyTiles();
  createOverlayLayers(map);
  // Leaflet fires `click` only for a real click: after a drag it does not, so a drag never picks.
  map.on("click", (event: L.LeafletMouseEvent) => {
    if (mapPick.active) mapPick.pick(event.latlng.lat, event.latlng.lng);
  });
  syncPin();
  syncPlacement();
  syncRoute();
  // Dragging the map by hand is the dispatcher taking over: Follow turns off.
  map.on("dragstart", () => selection.setFollow(false));
  map.on("move", () => {
    const c = map?.getCenter();
    if (c) center.value = { lat: c.lat, lon: c.lng };
    if (map) zoom.value = map.getZoom();
    if (userMoved && c) selection.viewport = { ...center.value, zoom: zoom.value };
  });
  // Any hand on the map (mouse, touch, wheel, keys, the zoom buttons) ends the automatic fit.
  for (const type of ["pointerdown", "wheel", "keydown"]) container.value.addEventListener(type, takeOver, { passive: true });
  if (savedView) {
    center.value = { lat: savedView.lat, lon: savedView.lon };
    zoom.value = savedView.zoom;
  }
  fitArea();
  sync();
  syncSelectedPoints();
  // The alert tray and splitters can both change the available map height.
  if (typeof ResizeObserver !== "undefined") {
    sizeObserver = new ResizeObserver(resizeMap);
    sizeObserver.observe(container.value);
  }
});

// One pass over the drones per change; only moved markers are touched, the map is not rebuilt.
watch(() => fleet.list, () => sync(), { flush: "post" });
watch(() => selection.selectedId, () => sync(), { flush: "post" });
watch(() => selection.follow, () => sync(), { flush: "post" }); // turning Follow on centres at once
// A drone picked in the fleet list comes into view once, at the current zoom (#285). A marker click
// does not ask: the drone is already in view. Not while picking, so the map stays under the click.
watch(() => selection.centreRequest, (request) => {
  const position = request && fleet.drones.get(request.id)?.state?.position;
  if (!map || !position || mapPick.active) return;
  takeOver();
  map.panTo([position.lat, position.lon], { animate: !reducedMotion.value });
}, { flush: "post" });
watch(
  [selectedDrone, () => mapPick.target, flightTarget, () => theme.resolved],
  syncSelectedPoints,
  { flush: "post" },
);
watch(() => mapPick.route, () => syncRoute(), { flush: "post" });
watch(() => mapPick.pin, () => syncPin(), { flush: "post" });
watch(() => [mapPick.positions, mapPick.placing, mapPick.pinning] as const, () => syncPlacement(), { flush: "post" });
watch(showAllHomes, () => syncOverlays(), { flush: "post" });
watch(trailMode, (mode) => {
  try {
    localStorage.setItem(TRAILS_KEY, mode);
  } catch {
    // Not saved; the choice still applies for this visit.
  }
  syncOverlays();
}, { flush: "post" });
watch(() => mapPick.active, () => sync(), { flush: "post" }); // Follow resumes when pick mode ends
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
  homePoint = null;
  draftPoint = null;
  flightPoint = null;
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
  hovered.clear();
});
</script>

<template>
  <section class="wrap">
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
      <template
        v-for="point in selectedPoints"
        :key="point.key"
      >
        <Teleport
          v-if="point.host && point.point"
          :to="point.host"
        >
          <AppTooltip
            :text="`${point.title} · ${selectedDrone?.name}`"
            :details="point.details"
          >
            <button
              type="button"
              class="point"
              :class="point.icon"
              :aria-label="[`${point.title} · ${selectedDrone?.name}`, point.details].filter(Boolean).join(', ')"
              :tabindex="mapPick.active ? -1 : undefined"
              :data-testid="point.testid"
              :data-lat="point.point.lat"
              :data-lon="point.point.lon"
            >
              <AppIcon
                :name="point.icon"
                :size="20"
              />
            </button>
          </AppTooltip>
        </Teleport>
      </template>
      <div class="tools">
        <MapPickBar @use-centre="placeAtCentre" />
      </div>
    </div>
    <div
      ref="layersRoot"
      class="layers"
      v-on="layers.handlers"
    >
      <IconButton
        ref="layersButton"
        icon="layers"
        :label="TRAIL_LABELS[trailMode]"
        :class="{ 'trails-active': trailMode !== 'off' }"
        :tooltip="!layers.open.value"
        :aria-expanded="layers.open.value"
        :aria-controls="layers.open.value ? layersId : undefined"
        data-testid="map-layers"
        @click="layers.toggle()"
      />
      <div
        v-if="layers.open.value"
        :id="layersId"
        class="layers-panel"
        role="group"
        aria-label="Map layers"
        data-testid="map-layers-panel"
      >
        <AppSelect
          label="Trails"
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
      </div>
    </div>
  </section>
</template>

<style scoped>
.point {
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  padding: 0;
  color: var(--accent);
  background: var(--panel);
  border: 1px solid var(--accent);
  border-radius: var(--radius-sm);
  pointer-events: auto;
  cursor: pointer;
}
.point.target {
  border: 0;
  border-radius: 50%;
}
.picking :deep(.selected-map-point .point) {
  pointer-events: none;
}

.wrap {
  position: relative;
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
.toggle {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-sm);
  cursor: pointer;
}
.toggle input {
  margin: 0;
  accent-color: var(--accent);
}
.stage {
  position: relative;
  flex: 1;
  min-height: 0;
  border-radius: var(--radius-lg);
  overflow: hidden;
  /* Tiles and markers stay under the layers menu, which is a sibling of this box. */
  isolation: isolate;
}
.map {
  position: absolute;
  inset: 0;
}
.map.picking,
.map.picking :deep(*) {
  cursor: crosshair !important;
}
/* Over the map's corner: no title row above it. Leaflet's own zoom buttons sit at the left. */
.layers {
  position: absolute;
  top: var(--space-2);
  right: var(--space-2);
  /* Above the map card and the missions column beside it. The header stays higher (1100). */
  z-index: 2;
}
.layers > :deep(.icon-btn) {
  color: var(--ink);
  background: var(--panel);
  border-color: var(--control-line);
}
.layers > :deep(.trails-active) {
  border-color: var(--accent);
}
.layers-panel {
  position: absolute;
  top: calc(100% + var(--space-1));
  right: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  width: 220px;
  padding: var(--space-3);
  background: var(--panel);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
.tools {
  position: absolute;
  bottom: var(--space-4);
  left: 50%;
  transform: translateX(-50%);
  z-index: 1100;
  /* One line where there is room: without it the box is at most half the map wide (it starts at 50%). */
  width: max-content;
  max-width: calc(100% - 24px);
  pointer-events: none;
}
</style>
