import L from "leaflet";
import type { FleetDrone } from "../stores/fleet";
import { markerLook } from "./markerStyle";

const SIZE = 18;
const SVG = "http://www.w3.org/2000/svg";

interface DrawnHome {
  icon: L.Marker;
  /** Invisible circle on the drones' canvas: the DOM icon lies under that canvas, so it gets no hover. */
  hover: L.CircleMarker;
  signature: string;
}

/** The glyph in its own box; Leaflet moves the box into the marker's element. */
function houseIcon(): HTMLElement {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("d", "M12 3 2 12h3v9h5v-6h4v6h5v-9h3z");
  svg.appendChild(path);
  const box = document.createElement("div");
  box.className = "home-glyph";
  box.appendChild(svg);
  return box;
}

export interface HomeLayerOptions {
  /** A pane under the drone markers, for the icons. */
  iconPane: string;
  /** Draws the dashed line, under the drone markers. */
  lineRenderer: L.Renderer;
}

/** Home icons (the selected drone's, or all) and the dashed line from the selected drone to its home. */
export function createHomeLayer(map: L.Map, { iconPane, lineRenderer }: HomeLayerOptions) {
  const drawn = new Map<string, DrawnHome>();
  let homeLine: L.Polyline | null = null;
  let lineSignature = "";

  function create(at: L.LatLng): DrawnHome {
    const icon = L.marker(at, {
      pane: iconPane,
      interactive: false,
      keyboard: false,
      icon: L.divIcon({ className: "home-icon", iconSize: [SIZE, SIZE], html: houseIcon() }),
    }).addTo(map);
    // No click handler, and behind every drone: a drone on top of its home gets the click.
    const hover = L.circleMarker(at, { radius: SIZE / 2, stroke: false, fillOpacity: 0 }).addTo(map);
    hover.bringToBack();
    hover.bindTooltip("", { direction: "top", offset: [0, -8], className: "drone-tag" });
    return { icon, hover, signature: "" };
  }

  function syncIcons(drones: FleetDrone[], selectedId: string | null, showAll: boolean): void {
    const seen = new Set<string>();
    for (const drone of drones) {
      const home = drone.home;
      if (!home || !(showAll || drone.id === selectedId)) continue;
      seen.add(drone.id);
      const color = markerLook(drone).path.fillColor ?? "";
      const text = `Home of ${drone.name}`;
      const signature = `${home.lat}|${home.lon}|${color}|${text}`;
      let entry = drawn.get(drone.id);
      if (entry?.signature === signature) continue;
      const at = L.latLng(home.lat, home.lon);
      if (!entry) {
        entry = create(at);
        drawn.set(drone.id, entry);
      }
      entry.signature = signature;
      entry.icon.setLatLng(at);
      entry.hover.setLatLng(at);
      const element = entry.icon.getElement();
      if (element) {
        element.style.color = color;
        element.setAttribute("role", "img");
        element.setAttribute("aria-label", text);
      }
      // Text node, never an HTML string: drone names are untrusted.
      const tip = document.createElement("span");
      tip.textContent = text;
      entry.hover.setTooltipContent(tip);
    }
    for (const [id, entry] of drawn) {
      if (seen.has(id)) continue;
      entry.icon.remove();
      entry.hover.remove();
      drawn.delete(id);
    }
  }

  function syncLine(drone: FleetDrone | undefined): void {
    const home = drone?.home;
    const position = drone?.state?.position;
    if (!drone || !home || !position) {
      homeLine?.remove();
      homeLine = null;
      lineSignature = "";
      return;
    }
    const color = markerLook(drone).path.fillColor ?? "";
    const signature = `${position.lat}|${position.lon}|${home.lat}|${home.lon}|${color}`;
    if (signature === lineSignature) return;
    lineSignature = signature;
    const ends = [L.latLng(position.lat, position.lon), L.latLng(home.lat, home.lon)];
    if (homeLine) {
      homeLine.setLatLngs(ends);
      homeLine.setStyle({ color });
    } else {
      homeLine = L.polyline(ends, {
        color,
        weight: 1.5,
        dashArray: "5 6",
        renderer: lineRenderer,
        interactive: false,
      }).addTo(map);
    }
  }

  function sync(drones: FleetDrone[], selectedId: string | null, showAll: boolean): void {
    syncIcons(drones, selectedId, showAll);
    syncLine(drones.find((drone) => drone.id === selectedId));
  }

  return { sync };
}
