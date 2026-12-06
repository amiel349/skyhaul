// Fake drone table behind GET /drones and GET /drones/{id}.
import type { Drone } from "../../src/api/types";
import { registerReset } from "../reset";

export const dronesDb = {
  drones: new Map<string, Drone>(),
  /** Ids a DELETE /drones/{id} asked for, in order (also the ones that were refused). */
  deleted: [] as string[],
  add(...drones: Drone[]): void {
    for (const drone of drones) this.drones.set(drone.id, drone);
  },
  get(id: string): Drone | undefined {
    return this.drones.get(id);
  },
  list(): Drone[] {
    return [...this.drones.values()];
  },
  remove(id: string): boolean {
    return this.drones.delete(id);
  },
  reset(): void {
    this.drones.clear();
    this.deleted.length = 0;
  },
};
registerReset(() => dronesDb.reset());
