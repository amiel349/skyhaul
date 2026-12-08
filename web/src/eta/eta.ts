// Time to destination: the formula of contracts/eta/README.md (ADR 0025).
// The fleet API has a Python copy; both run every case in contracts/eta/cases.json.
// Pure functions: no Vue, no clock.

export const EARTH_RADIUS_M = 6371008.8;
export const CLIMB_MPS = 3;
export const DESCEND_MPS = 2;
export const BATTERY_WARNING_RATIO = 0.8;
/** The simulator's cruise speed until a SET_SPEED is accepted. */
export const DEFAULT_CRUISE_MPS = 10;

export interface Point {
  lat: number;
  lon: number;
}

/** The inputs of the README's table, one field each. */
export interface Trip {
  position: Point;
  altitude_m: number;
  flight_state: string;
  link: "UP" | "LOST";
  cruise_mps: number;
  takeoff_altitude_m: number | null;
  targets: Point[];
  lands_at_end: boolean;
  home: Point;
  est_remaining_s: number | null;
}

export interface Estimate {
  eta_s: number | null;
  stops_s: number[];
  battery_warning: boolean;
}

export const NO_ESTIMATE: Estimate = { eta_s: null, stops_s: [], battery_warning: false };

const ON_GROUND = new Set(["LANDED", "ARMED"]);
const rad = (degrees: number): number => (degrees * Math.PI) / 180;

/** `floor(x + 0.5)`, half up. */
export const roundHalfUp = (seconds: number): number => Math.floor(seconds + 0.5);

/** Haversine great-circle distance in meters. */
export function distanceM(a: Point, b: Point): number {
  const phi1 = rad(a.lat);
  const phi2 = rad(b.lat);
  const h = Math.sin((phi2 - phi1) / 2) ** 2 + Math.cos(phi1) * Math.cos(phi2) * Math.sin(rad(b.lon - a.lon) / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

/**
 * Seconds to each target and to the end of the plan, and the battery warning.
 * Inputs the README rules out (a cruise speed that is not positive, a ground start with no takeoff altitude) give no estimate.
 */
export function estimate(trip: Trip): Estimate {
  if (trip.link === "LOST" || trip.flight_state === "LANDING" || trip.targets.length === 0) return NO_ESTIMATE;
  if (!(trip.cruise_mps > 0)) return NO_ESTIMATE;
  let altitude = trip.altitude_m;
  let t = 0;
  if (ON_GROUND.has(trip.flight_state)) {
    if (trip.takeoff_altitude_m === null) return NO_ESTIMATE;
    altitude = trip.takeoff_altitude_m;
    t = altitude / CLIMB_MPS;
  }
  const stops: number[] = [];
  let previous = trip.position;
  for (const target of trip.targets) {
    t += distanceM(previous, target) / trip.cruise_mps;
    stops.push(t);
    previous = target;
  }
  const descent = altitude / DESCEND_MPS;
  const total = trip.lands_at_end ? t + descent : t;
  const wayHome = trip.lands_at_end ? 0 : distanceM(previous, trip.home) / trip.cruise_mps + descent;
  const warning = trip.est_remaining_s !== null && total + wayHome > BATTERY_WARNING_RATIO * trip.est_remaining_s;
  return { eta_s: roundHalfUp(total), stops_s: stops.map(roundHalfUp), battery_warning: warning };
}
