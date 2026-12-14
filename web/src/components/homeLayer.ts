import L from "leaflet";
import type { FleetDrone } from "../stores/fleet";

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

/** The optional fleet-wide home icons, behind the selected drone's overlays. */
export function createHomeLayer(map: L.Map, iconPane: string) {
  const drawn = new Map<string, DrawnHome>();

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

  function sync(drones: FleetDrone[], selectedId: string | null, showAll: boolean): void {
    const seen = new Set<string>();
    for (const drone of drones) {
      const home = drone.home;
      if (!home || !showAll || drone.id === selectedId) continue;
      seen.add(drone.id);
      const text = `Home · ${drone.name}`;
      const signature = `${home.lat}|${home.lon}|${text}`;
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
        element.style.color = "var(--muted)";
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

  return { sync };
}
