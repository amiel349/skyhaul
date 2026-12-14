// Fake command table behind GET and POST /drones/{id}/commands: a POST shows up in the next GET.
import type { Command, FlyTo } from "../../src/api/types";
import type { Body } from "../api";
import { commandFaketory } from "../faketories";
import { registerReset } from "../reset";

export interface SentRequest {
  droneId: string;
  idempotencyKey: string | null;
  body: Body<"/drones/{drone_id}/commands", "post">;
}

export const commandsDb = {
  commands: [] as Command[],
  /** Every POST the API received, in order (recorded before it is answered). */
  requests: [] as SentRequest[],
  flyToRequests: [] as { droneId: string; body: FlyTo }[],
  /** The drone id of every GET of a command history. */
  listed: [] as string[],
  add(...commands: Command[]): void {
    this.commands.push(...commands);
  },
  forDrone(droneId: string): Command[] {
    return this.commands.filter((c) => c.drone_id === droneId);
  },
  /** What a 202 stores: a SENT command of the requested type. */
  create(droneId: string, body: SentRequest["body"]): Command {
    const command = commandFaketory.build({
      id: `cmd-${this.requests.length}`,
      drone_id: droneId,
      type: body.type,
      payload: body.payload,
      status: "SENT",
    });
    this.commands.push(command);
    return command;
  },
  createFlyTo(droneId: string, body: FlyTo, confirmed: number): Command[] {
    const flight = this.flyToRequests.length;
    const payloads = [{}, { altitude_m: body.altitude_m }, body];
    const commands = (["ARM", "TAKEOFF", "GOTO"] as const).map((type, index) => commandFaketory.build({
      id: `fly-to-${flight}-${type}`,
      correlation_id: `fly-to-${flight}`,
      drone_id: droneId,
      type,
      // The generated Command payload is unstructured.
      payload: payloads[index] as unknown as Command["payload"],
      created_at: new Date(Date.UTC(2026, 0, 1, 0, flight, index)).toISOString(),
      status: index < confirmed ? "SENT" : "FAILED",
    }));
    this.add(...commands);
    return commands;
  },
  reset(): void {
    this.commands = [];
    this.requests = [];
    this.flyToRequests = [];
    this.listed = [];
  },
};
registerReset(() => commandsDb.reset());
