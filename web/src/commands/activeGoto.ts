// Command history identifies the operation. Telemetry says whether the aircraft is still executing it.
import type { Command, DroneLiveState } from "../api/types";

export function latestAcceptedMovement(commands: readonly Command[]): Command | undefined {
  // The store orders commands newest first. Changing speed does not change the destination.
  return commands.find(({ status, type }) => status === "ACKED" && type !== "SET_SPEED");
}

export function reportedGotoCandidate(state: DroneLiveState | null | undefined) {
  return state?.flight_state === "FLYING" && state.link === "UP" && !state.mission_id ? state.target : null;
}

export function activeGoto(state: DroneLiveState | null | undefined, commands: readonly Command[]) {
  const reported = reportedGotoCandidate(state);
  const command = latestAcceptedMovement(commands);
  if (!reported || command?.type !== "GOTO") return null;

  // The generated payload type is unstructured. Both coordinates must match the server report.
  const { lat, lon } = command.payload;
  return lat === reported.lat && lon === reported.lon ? { lat: reported.lat, lon: reported.lon } : null;
}
