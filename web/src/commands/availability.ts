// Which commands cannot work for a drone right now, and why (issue #109).
//
// Source of truth: the preconditions of the simulator's handlers,
// services/drone_sim/src/skyhaul_drone_sim/handlers.py (AIRBORNE is in model.py). Change them together.
//
// Only what the UI knows for certain blocks a command; the server and the drone still decide the rest:
// - a lost link or a dropped socket means the values may be old, so nothing is blocked;
// - a missing flight state or battery blocks nothing that depends on it;
// - MISSION_ACTIVE (GOTO) is not predicted: live state `mission_id` is cleared by a final status, but
//   it appears up to 2 s after the start and stays if no final status arrives;
// - OUT_OF_BOUNDS depends on the geofence, which the UI does not have.
import type { components, DirectCommandType, DroneLiveState } from "../api/types";

type FlightState = components["schemas"]["FlightState"];

/** handlers.py MIN_ARM_BATTERY_PCT: ARM is refused below this. */
const MIN_ARM_BATTERY_PCT = 15;
/** behaviors.py CRITICAL_BATTERY_PCT: at or below this, TAKEOFF, GOTO and SET_SPEED are refused. */
const CRITICAL_BATTERY_PCT = 10;

type Phase = "landed" | "armed" | "airborne";

const PHASE: Record<FlightState, Phase> = {
  LANDED: "landed",
  ARMED: "armed",
  TAKING_OFF: "airborne",
  HOVERING: "airborne",
  FLYING: "airborne",
  RETURNING: "airborne",
  LANDING: "airborne",
};

const NEEDS_AIRBORNE: Partial<Record<Phase, string>> = { landed: "Arm and take off first", armed: "Take off first" };

/** Per command, the flight phases that refuse it (INVALID_STATE). SET_SPEED works in all of them. */
const WRONG_PHASE: Record<DirectCommandType, Partial<Record<Phase, string>>> = {
  ARM: { armed: "Already armed", airborne: "Already in the air" },
  TAKEOFF: { landed: "Arm the drone first", airborne: "Already in the air" },
  GOTO: NEEDS_AIRBORNE,
  RETURN_HOME: NEEDS_AIRBORNE,
  LAND: NEEDS_AIRBORNE,
  SET_SPEED: {},
};

const critical = (pct: number): string | null =>
  pct <= CRITICAL_BATTERY_PCT ? `Battery at or below ${CRITICAL_BATTERY_PCT}%` : null;

/** Per command, the reason a known battery level refuses it (BATTERY_TOO_LOW). */
const LOW_BATTERY: Partial<Record<DirectCommandType, (pct: number) => string | null>> = {
  ARM: (pct) => (pct < MIN_ARM_BATTERY_PCT ? `Battery below ${MIN_ARM_BATTERY_PCT}%` : null),
  TAKEOFF: critical,
  GOTO: critical,
  SET_SPEED: critical,
};

/**
 * A short reason when the drone is certain to refuse the command, otherwise null.
 * `connected`: live updates are arriving, so `state` is current.
 * The flight state is checked before the battery, in the order the simulator does it.
 */
export function blockedReason(type: DirectCommandType, state: DroneLiveState | null, connected: boolean): string | null {
  if (!connected || !state || state.link === "LOST") return null;
  const phase = state.flight_state ? PHASE[state.flight_state] : undefined;
  const wrongPhase = phase ? WRONG_PHASE[type][phase] : undefined;
  if (wrongPhase) return wrongPhase;
  return state.battery_pct === null ? null : (LOW_BATTERY[type]?.(state.battery_pct) ?? null);
}

/**
 * The same for launching a mission. The API arms a LANDED drone first, then sends START_MISSION, which
 * needs an armed or airborne drone, so no flight phase is refused: only the battery is (ARM below 15%,
 * START_MISSION at or below 10%). A running mission is not predicted, as for GOTO; the server answers 409.
 */
export function missionBlockedReason(state: DroneLiveState | null, connected: boolean): string | null {
  if (!connected || !state || state.link === "LOST" || state.battery_pct === null) return null;
  const arming = state.flight_state === "LANDED" ? (LOW_BATTERY.ARM?.(state.battery_pct) ?? null) : null;
  return arming ?? critical(state.battery_pct);
}
