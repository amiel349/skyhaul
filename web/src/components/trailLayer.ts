import L from "leaflet";
import type { FleetDrone } from "../stores/fleet";
import type { Trail } from "../stores/trail";
import { markerLook } from "./markerStyle";

interface DrawnTrail {
  line: L.Polyline;
  trail: Trail;
  /** `trail.added` when the line was last brought up to date. */
  added: number;
  style: string;
}

const pointsOn = (line: L.Polyline) => line.getLatLngs() as L.LatLng[]; // flat: the array Leaflet draws from

/**
 * One line per drone. A line is created once; after that new points are appended to it (and the
 * oldest dropped), so a moving fleet never rebuilds its lines.
 */
export function createTrailLayer(map: L.Map, renderer: L.Renderer) {
  const drawn = new Map<string, DrawnTrail>();

  function append(entry: DrawnTrail): void {
    const { line, trail } = entry;
    const fresh = Math.min(trail.added - entry.added, trail.points.length);
    if (fresh === 0) return;
    const latLngs = pointsOn(line);
    latLngs.splice(0, Math.max(0, latLngs.length + fresh - trail.points.length));
    for (const point of trail.points.slice(-fresh)) line.addLatLng([point.lat, point.lon]);
    entry.added = trail.added;
  }

  /** Bring the lines up to date and return how many points are on the map. */
  function sync(
    drones: FleetDrone[],
    trails: ReadonlyMap<string, Trail>,
    selectedId: string | null,
    visible: boolean,
  ): number {
    const seen = new Set<string>();
    let total = 0;
    let raise = false;
    for (const drone of visible ? drones : []) {
      const trail = trails.get(drone.id);
      if (!trail || trail.points.length < 2) continue; // one point is not a line yet
      seen.add(drone.id);
      const selected = drone.id === selectedId;
      const color = markerLook(drone).path.fillColor ?? "";
      const options: L.PolylineOptions = { color, weight: selected ? 5 : 2, opacity: selected ? 0.95 : 0.45 };
      const style = `${color}|${selected}`;
      let entry = drawn.get(drone.id);
      // Another trail object means the old one was cleared: start the line again.
      if (entry && entry.trail !== trail) {
        entry.line.remove();
        entry = undefined;
      }
      if (entry) {
        append(entry);
        if (entry.style !== style) {
          entry.line.setStyle(options);
          entry.style = style;
          raise = true;
        }
      } else {
        const line = L.polyline(
          trail.points.map((point) => L.latLng(point.lat, point.lon)),
          { ...options, renderer, interactive: false },
        ).addTo(map);
        entry = { line, trail, added: trail.added, style };
        drawn.set(drone.id, entry);
        raise = true;
      }
      total += pointsOn(entry.line).length;
    }
    for (const [id, entry] of drawn) {
      if (seen.has(id)) continue;
      entry.line.remove();
      drawn.delete(id);
    }
    // The selected trail stays above the others, also above lines added after it.
    if (raise && selectedId) drawn.get(selectedId)?.line.bringToFront();
    return total;
  }

  return { sync };
}
