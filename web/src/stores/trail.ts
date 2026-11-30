/** Where a drone has just been: a short, capped buffer per drone, fed by `drone.state` events only. */
// About 3 minutes of flight at one position a second: at 10 m/s some 2 km, long enough to see at
// the zoom the map opens on. The map fades the older part (components/trailLayer.ts).
export const TRAIL_MAX = 180;
/** A position closer than this to the last stored one is skipped (GPS noise, hovering). */
export const TRAIL_MIN_STEP_M = 5;

export interface TrailPoint {
  lat: number;
  lon: number;
}

export interface Trail {
  /** Oldest first, never more than TRAIL_MAX. Changed in place. */
  points: TrailPoint[];
  /** How many points were ever stored, so the map can tell which ones it has not drawn yet. */
  added: number;
}

const METRES_PER_DEGREE = 111_320;

/** Flat-earth distance: more than accurate enough for steps of a few metres. */
export function metresBetween(a: TrailPoint, b: TrailPoint): number {
  const east = (b.lon - a.lon) * Math.cos((((a.lat + b.lat) / 2) * Math.PI) / 180);
  return Math.hypot(b.lat - a.lat, east) * METRES_PER_DEGREE;
}

/** Store a position. A long jump (link back after a loss) is kept as is: one straight segment. */
export function recordPoint(trails: Map<string, Trail>, id: string, { lat, lon }: TrailPoint): void {
  let trail = trails.get(id);
  if (!trail) {
    trail = { points: [], added: 0 };
    trails.set(id, trail);
  }
  const last = trail.points.at(-1);
  if (last && metresBetween(last, { lat, lon }) < TRAIL_MIN_STEP_M) return;
  trail.points.push({ lat, lon });
  if (trail.points.length > TRAIL_MAX) trail.points.shift();
  trail.added++;
}
