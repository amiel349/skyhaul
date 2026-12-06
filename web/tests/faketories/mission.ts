import type { Mission, MissionEvent, Waypoint } from "../../src/api/types";

const waypoint = (lat: number): Waypoint => ({ lat, lon: 34.8, altitude_m: 30 });

export const missionFaketory = {
  build(over: Partial<Mission> = {}): Mission {
    return {
      id: "00000000-0000-4000-8000-0000000000b1",
      drone_id: "d1",
      name: null,
      state: "PLANNED",
      waypoints: [waypoint(32.01), waypoint(32.02)],
      correlation_id: "00000000-0000-4000-8000-0000000000e1",
      created_by: "00000000-0000-4000-8000-000000000001",
      created_at: "2026-01-01T00:00:00Z",
      started_at: null,
      ended_at: null,
      failure_reason: null,
      waypoint_index: null,
      progress_pct: null,
      ...over,
    };
  },
  /** `count` waypoints in a line. */
  waypoints(count: number): Waypoint[] {
    return Array.from({ length: count }, (_, index) => waypoint(32.01 + index / 100));
  },
  event(over: Partial<MissionEvent> = {}): MissionEvent {
    return {
      id: 1,
      mission_id: "00000000-0000-4000-8000-0000000000b1",
      ts: "2026-01-01T00:00:00Z",
      kind: "created",
      // The generated type says Record<string, never>; the real data depends on the kind.
      data: { state: "PLANNED" } as unknown as MissionEvent["data"],
      ...over,
    };
  },
  /** `data` of an event, whose generated type is empty. */
  eventData(data: Record<string, string>): MissionEvent["data"] {
    return data as unknown as MissionEvent["data"];
  },
};
