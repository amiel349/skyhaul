// How a mission and its history read on screen.
import type { Mission, MissionEvent, MissionEventKind, MissionState, Waypoint } from "../api/types";
import { commandLabel } from "../commands/outcome";
import type { CommandType } from "../api/types";
import { humanize, NO_DATA } from "./format";
import type { ChipView, Tone } from "./status";

const TONE: Record<MissionState, Tone> = {
  PLANNED: "neutral",
  DISPATCHING: "warn",
  ACTIVE: "accent",
  COMPLETED: "ok",
  ABORTED: "warn",
  FAILED: "crit",
  CANCELLED: "neutral",
};

export const MISSION_STATES = Object.keys(TONE) as MissionState[];

export const missionChip = (state: MissionState): ChipView & { icon?: "check" } => ({
  state,
  text: humanize(state),
  tone: TONE[state],
  ...(state === "COMPLETED" ? { icon: "check" } : {}),
});

/** `waypoint_index` counts from zero, and equals the number of waypoints once the last one is reached. */
export function waypointText({ waypoint_index, waypoints }: Mission): string {
  if (waypoint_index === null) return NO_DATA;
  return `Waypoint ${Math.min(waypoint_index + 1, waypoints.length)} of ${waypoints.length}`;
}

export const progressText = (pct: number | null): string => (pct === null ? NO_DATA : `${Math.round(pct)}%`);

export const MISSION_EVENT_LABEL: Record<MissionEventKind, string> = {
  created: "Created",
  command: "Command requested",
  state_changed: "State changed",
  status: "Drone reported",
  renamed: "Renamed",
};

/** `data` is untyped in the contract: only strings and numbers are shown, as text. */
export function eventText({ kind, data }: Pick<MissionEvent, "kind" | "data">): string {
  const values = data as Record<string, unknown>;
  const text = (key: string): string => {
    const value = values[key];
    return typeof value === "string" || typeof value === "number" ? String(value) : "";
  };
  const detail = (head: string, value: string): string => (value ? `${head}: ${value}` : head);
  switch (kind) {
    case "created":
      return detail("Mission created", humanize(text("state")));
    case "command": {
      const type = text("type");
      const label = commandLabel(type as CommandType) ?? humanize(type);
      return label ? `${label} requested` : "Command requested";
    }
    case "state_changed":
      return detail("State changed", [humanize(text("to") || text("state")), humanize(text("reason"))].filter(Boolean).join(" · "));
    case "status":
      return detail("Drone reported", humanize(text("state")));
    case "renamed":
      return detail("Renamed", text("name"));
  }
}

/** A stop as a short row: "1 · 32.0483, 34.7925 · 30 m". `index` counts from zero. */
export const stopText = (point: Waypoint, index: number): string =>
  `${index + 1} · ${point.lat.toFixed(4)}, ${point.lon.toFixed(4)} · ${Math.round(point.altitude_m)} m`;

const OUTCOME: Partial<Record<MissionState, string>> = {
  COMPLETED: "Completed",
  ABORTED: "Aborted",
  FAILED: "Failed",
  CANCELLED: "Cancelled",
};

/** The word of the outcome line of a finished mission ("Completed"), or null while it is not finished. */
export const outcomeWord = (state: MissionState): string | null => OUTCOME[state] ?? null;

/** The one time a mission row shows: when it was created (a plan), started (live) or ended (finished). */
export function whenOf(mission: Mission): { verb: string; iso: string } {
  if (mission.state === "PLANNED") return { verb: "Created", iso: mission.created_at };
  if (mission.state === "DISPATCHING" || mission.state === "ACTIVE") return { verb: "Started", iso: mission.started_at ?? mission.created_at };
  return { verb: "Ended", iso: mission.ended_at ?? mission.created_at };
}
