// Trips for the live display, built from what the stores hold (socket telemetry and missions).
import type { Drone, DroneLiveState, Mission } from "../api/types";
import { DEFAULT_CRUISE_MPS, type Point, type Trip } from "./eta";

/** The states in which "time to the target" means something. HOVERING, LANDING and the ground states do not show it. */
const EN_ROUTE = new Set(["FLYING", "RETURNING"]);

function tripFor(state: DroneLiveState, home: Point | undefined, targets: Point[], landsAtEnd: boolean): Trip | null {
  if (!state.position || !state.flight_state || targets.length === 0) return null;
  const last = targets[targets.length - 1] as Point;
  return {
    position: state.position,
    altitude_m: state.position.altitude_m,
    flight_state: state.flight_state,
    link: state.link,
    cruise_mps: state.cruise_mps ?? DEFAULT_CRUISE_MPS,
    takeoff_altitude_m: null,
    targets,
    lands_at_end: landsAtEnd,
    home: home ?? last,
    est_remaining_s: null,
  };
}

/** The drone's own target while it is FLYING or RETURNING (a return ends with the landing). */
export function targetTrip(drone: Pick<Drone, "home"> | { home?: Point }, state: DroneLiveState | null): Trip | null {
  if (!state?.target || !state.flight_state || !EN_ROUTE.has(state.flight_state)) return null;
  return tripFor(state, drone.home, [state.target], state.flight_state === "RETURNING");
}

/** An ACTIVE mission: the waypoints from the one being flown to on. Null once the last one is reached. */
export function missionTrip(mission: Mission, drone: { home?: Point; state: DroneLiveState | null } | undefined): Trip | null {
  if (mission.state !== "ACTIVE" || !drone?.state) return null;
  const targets = mission.waypoints.slice(mission.waypoint_index ?? 0);
  return tripFor(drone.state, drone.home, targets, false);
}
