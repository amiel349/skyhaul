// The title of a mission, shared by the store and the components.
import type { Mission } from "../api/types";
import { formatPoint } from "../components/format";

/** The name the dispatcher gave, else "Mission to <lat, lon>" of the last waypoint (design note m5b). */
export function missionTitle({ name, waypoints }: Pick<Mission, "name" | "waypoints">): string {
  if (name) return name;
  const last = waypoints.at(-1);
  return last ? `Mission to ${formatPoint(last)}` : "Mission";
}
