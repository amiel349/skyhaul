// The title of a mission, shared by the store and the components.
import type { Mission } from "../api/types";

/**
 * The name the dispatcher gave, else "<drone> · <N> stops" ("Sandbox drone 5 · 12 stops"). `droneName`
 * is the drone's name when the caller knows it; the drone's id stands in until then.
 */
export function missionTitle({ name, waypoints, drone_id }: Pick<Mission, "name" | "waypoints" | "drone_id">, droneName?: string): string {
  if (name) return name;
  const count = waypoints.length;
  return `${droneName ?? drone_id} · ${count} ${count === 1 ? "stop" : "stops"}`;
}
