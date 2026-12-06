// How a mission and its history read on screen.
import type { Mission, MissionEvent, MissionState } from "../api/types";
import { formatPoint, NO_DATA } from "./format";
import type { ChipView, Tone } from "./status";

const TONE: Record<MissionState, Tone> = {
  PLANNED: "neutral",
  DISPATCHING: "warn",
  ACTIVE: "ok",
  COMPLETED: "ok",
  ABORTED: "warn",
  FAILED: "crit",
  CANCELLED: "neutral",
};

export const MISSION_STATES = Object.keys(TONE) as MissionState[];

export const missionChip = (state: MissionState): ChipView => ({ text: state, tone: TONE[state] });

/** `waypoint_index` counts from zero, and equals the number of waypoints once the last one is reached. */
export function waypointText({ waypoint_index, waypoints }: Mission): string {
  if (waypoint_index === null) return NO_DATA;
  return `Waypoint ${Math.min(waypoint_index + 1, waypoints.length)} of ${waypoints.length}`;
}

export const progressText = (pct: number | null): string => (pct === null ? NO_DATA : `${Math.round(pct)}%`);

/** `data` is untyped in the contract: only strings and numbers are shown, as text. */
export function eventText({ kind, data }: MissionEvent): string {
  const values = data as Record<string, unknown>;
  const text = (key: string): string => {
    const value = values[key];
    return typeof value === "string" || typeof value === "number" ? String(value) : "";
  };
  const detail = (head: string, value: string): string => (value ? `${head}: ${value}` : head);
  switch (kind) {
    case "created":
      return detail("Created", text("state"));
    case "command":
      return detail("Command", text("type"));
    case "state_changed":
      return detail("State changed", [text("state"), text("reason")].filter(Boolean).join(", "));
    case "status":
      return detail("Drone status", text("state"));
    case "renamed":
      return detail("Renamed", text("name"));
  }
}

/** The name the dispatcher gave, else "Mission to <lat, lon>" of the last waypoint (design note m5b). */
export function missionTitle({ name, waypoints }: Pick<Mission, "name" | "waypoints">): string {
  if (name) return name;
  const last = waypoints.at(-1);
  return last ? `Mission to ${formatPoint(last)}` : "Mission";
}
