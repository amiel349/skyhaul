import L from "leaflet";
import type { FleetDrone } from "../stores/fleet";
import type { Trail } from "../stores/trail";
import { markerLook } from "./markerStyle";

/** Which trails the map draws. */
export type TrailMode = "all" | "selected" | "off";

/**
 * A trail fades towards its old end. Leaflet gives a line one opacity, so a trail is a chain of
 * short lines ("pieces"), each fainter the older it is. Neighbours share their joint point.
 */
export const TRAIL_PIECE = 30;
/** Opacity by age in pieces, newest first; anything older takes the last value. */
const FADE = [0.8, 0.8, 0.62, 0.46, 0.32, 0.2, 0.12];
const SELECTED_FADE = [0.95, 0.95, 0.8, 0.65, 0.5, 0.36, 0.25];

interface DrawnTrail {
  /** Oldest first, never empty. */
  pieces: L.Polyline[];
  trail: Trail;
  /** `trail.added` when the pieces were last brought up to date. */
  added: number;
  style: string;
}

const pointsOn = (line: L.Polyline) => line.getLatLngs() as L.LatLng[]; // flat: the array Leaflet draws from
/** Points of the trail on a piece, not counting the joint it shares with the older piece. */
const ownPoints = (pieces: L.Polyline[], index: number) => pointsOn(pieces[index]!).length - (index > 0 ? 1 : 0);
const drawnPoints = (pieces: L.Polyline[]) => pieces.reduce((sum, _piece, index) => sum + ownPoints(pieces, index), 0);

/**
 * One chain per drone. New points are appended to its newest piece (and the oldest points dropped),
 * so a moving fleet never rebuilds its lines.
 */
export function createTrailLayer(map: L.Map, renderer: L.Renderer) {
  const drawn = new Map<string, DrawnTrail>();

  const newPiece = (points: L.LatLng[]) => L.polyline(points, { renderer, interactive: false }).addTo(map);

  /** Add one point at the new end. True when that started a new piece. */
  function push(pieces: L.Polyline[], point: { lat: number; lon: number }): boolean {
    const newest = pieces.length - 1;
    const full = ownPoints(pieces, newest) >= TRAIL_PIECE;
    if (full) pieces.push(newPiece([pointsOn(pieces[newest]!).at(-1)!]));
    pieces.at(-1)!.addLatLng([point.lat, point.lon]);
    return full;
  }

  /** Drop the oldest points until no more than `keep` are drawn. True when a piece went away. */
  function trim(pieces: L.Polyline[], keep: number): boolean {
    let excess = drawnPoints(pieces) - keep;
    let removed = false;
    let shortened = false;
    for (;;) {
      // A piece left with only its joint draws nothing, and the next piece has that point too.
      if (pieces.length > 1 && pointsOn(pieces[0]!).length <= 1) {
        pieces.shift()!.remove();
        removed = true;
        shortened = false;
        continue;
      }
      if (excess <= 0) break;
      pointsOn(pieces[0]!).shift();
      shortened = true;
      excess--;
    }
    if (shortened) pieces[0]!.redraw();
    return removed;
  }

  /** True when pieces were added or removed, so ages and stacking changed. */
  function append(entry: DrawnTrail): boolean {
    const { pieces, trail } = entry;
    const fresh = Math.min(trail.added - entry.added, trail.points.length);
    if (fresh === 0) return false;
    let changed = false;
    for (const point of trail.points.slice(-fresh)) changed = push(pieces, point) || changed;
    changed = trim(pieces, trail.points.length) || changed;
    entry.added = trail.added;
    return changed;
  }

  function build(trail: Trail): L.Polyline[] {
    const [first, ...rest] = trail.points;
    const pieces = [newPiece([L.latLng(first!.lat, first!.lon)])];
    for (const point of rest) push(pieces, point);
    return pieces;
  }

  function paint(pieces: L.Polyline[], color: string, selected: boolean): void {
    const fade = selected ? SELECTED_FADE : FADE;
    pieces.forEach((piece, index) => {
      const age = pieces.length - 1 - index;
      piece.setStyle({ color, weight: selected ? 5 : 3, opacity: fade[Math.min(age, fade.length - 1)]! });
    });
  }

  const remove = (entry: DrawnTrail) => entry.pieces.forEach((piece) => piece.remove());

  /** Bring the lines up to date and return how many points are on the map. */
  function sync(
    drones: FleetDrone[],
    trails: ReadonlyMap<string, Trail>,
    selectedId: string | null,
    mode: TrailMode,
  ): number {
    const wanted = mode === "all" ? drones : mode === "selected" ? drones.filter((d) => d.id === selectedId) : [];
    const seen = new Set<string>();
    let total = 0;
    let raise = false;
    for (const drone of wanted) {
      const trail = trails.get(drone.id);
      if (!trail || trail.points.length < 2) continue; // one point is not a line yet
      seen.add(drone.id);
      const selected = drone.id === selectedId;
      const color = markerLook(drone).path.fillColor ?? "";
      const style = `${color}|${selected}`;
      let entry = drawn.get(drone.id);
      // Another trail object means the old one was cleared: start the lines again.
      if (entry && entry.trail !== trail) {
        remove(entry);
        entry = undefined;
      }
      let repaint = false;
      if (entry) {
        repaint = append(entry) || entry.style !== style;
      } else {
        entry = { pieces: build(trail), trail, added: trail.added, style };
        drawn.set(drone.id, entry);
        repaint = true;
      }
      if (repaint) {
        paint(entry.pieces, color, selected);
        entry.style = style;
        raise = true;
      }
      total += drawnPoints(entry.pieces);
    }
    for (const [id, entry] of drawn) {
      if (seen.has(id)) continue;
      remove(entry);
      drawn.delete(id);
    }
    // The selected trail stays above the others, also above lines added after it.
    if (raise && selectedId) drawn.get(selectedId)?.pieces.forEach((piece) => piece.bringToFront());
    return total;
  }

  return { sync };
}
