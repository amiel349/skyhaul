// Fake mission table behind /missions: what a write changes shows up in the next read.
import type { Mission, MissionEvent, MissionState } from "../../src/api/types";
import { missionFaketory } from "../faketories/mission";
import { registerReset } from "../reset";

export interface MissionRequest {
  /** "create", "start", "cancel", "abort", "rename" or "remove". */
  action: string;
  id: string | null;
  body: unknown;
  idempotencyKey: string | null;
}

export const missionsDb = {
  missions: new Map<string, Mission>(),
  events: [] as MissionEvent[],
  /** Every write the API received, in order (recorded before it is answered). */
  requests: [] as MissionRequest[],
  /** The query of every GET /missions. */
  listed: [] as URLSearchParams[],
  add(...missions: Mission[]): void {
    for (const mission of missions) this.missions.set(mission.id, mission);
  },
  addEvents(...events: MissionEvent[]): void {
    this.events.push(...events);
  },
  create(body: Pick<Mission, "drone_id" | "waypoints"> & { start?: boolean; name?: string }): Mission {
    const mission = missionFaketory.build({
      id: `00000000-0000-4000-8000-0000000009${String(this.missions.size).padStart(2, "0")}`,
      drone_id: body.drone_id,
      name: body.name ?? null,
      waypoints: body.waypoints,
      state: body.start ? "DISPATCHING" : "PLANNED",
    });
    this.add(mission);
    return mission;
  },
  /** Move a mission, as the server or the drone would; returns what `mission.updated` carries. */
  move(id: string, state: MissionState, over: Partial<Mission> = {}): Mission {
    const current = this.missions.get(id) ?? missionFaketory.build({ id });
    const next = { ...current, ...over, state };
    this.missions.set(id, next);
    return next;
  },
  reset(): void {
    this.missions.clear();
    this.events = [];
    this.requests = [];
    this.listed = [];
  },
};
registerReset(() => missionsDb.reset());
