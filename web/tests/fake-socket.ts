// Stands in for realtime/socket.ts: tests drive the handlers the fleet store registered.
// The component setup mocks the module for every component test; a unit test adds
// vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket")) itself.
import type { FleetSocketHandlers } from "../src/realtime/socket";
import type { components } from "@contracts/api/fleet-api.v1";
import { registerReset } from "./reset";

export const fake = {
  handlers: null as FleetSocketHandlers | null,
  open: false,
  /** How many times an open socket was dropped and reopened (a token change). */
  reconnects: 0,
  /** How many times the socket was opened and closed. */
  opened: 0,
  closed: 0,
  reset(): void {
    this.handlers = null;
    this.open = false;
    this.reconnects = 0;
    this.opened = 0;
    this.closed = 0;
  },
};

export function openFleetSocket(_getToken: () => string | null, handlers: FleetSocketHandlers): void {
  fake.handlers = handlers;
  fake.open = true;
  fake.opened += 1;
}

export function reconnectFleetSocket(): void {
  if (fake.open) fake.reconnects += 1;
}

export function closeFleetSocket(): void {
  fake.open = false;
  fake.closed += 1;
}

/** The server's push events, by socket.io event name, with the schema of the payload each one carries. */
export const PUSH_SCHEMAS = {
  "drone.state": "DroneStateEvent",
  "command.updated": "CommandUpdatedEvent",
  "mission.updated": "MissionUpdatedEvent",
  "mission.removed": "MissionRemovedEvent",
  "alert.raised": "AlertRaisedEvent",
  "alert.updated": "AlertUpdatedEvent",
  "alert.removed": "AlertRemovedEvent",
  "sandbox.updated": "SandboxUpdatedEvent",
} as const satisfies Record<string, keyof components["schemas"]>;

type PushEvents = { [E in keyof typeof PUSH_SCHEMAS]: components["schemas"][(typeof PUSH_SCHEMAS)[E]] };

/** Which handler each event goes to. `src/realtime/socket.test.ts` holds both maps to the spec and the real socket. */
export const PUSH_HANDLERS = {
  "drone.state": "onDroneState",
  "command.updated": "onCommandUpdated",
  "mission.updated": "onMissionUpdated",
  "mission.removed": "onMissionRemoved",
  "alert.raised": "onAlertRaised",
  "alert.updated": "onAlertUpdated",
  "alert.removed": "onAlertRemoved",
  "sandbox.updated": "onSandboxUpdated",
} as const satisfies { [E in keyof PushEvents]: HandlerOf<PushEvents[E]> };

/**
 * The handlers whose one parameter accepts `Data`. It catches most wrong handlers, not all: a mission also
 * fits `onMissionRemoved`. The test in `src/realtime/socket.test.ts` is what proves the mapping.
 */
type HandlerOf<Data> = {
  [H in keyof FleetSocketHandlers]: Parameters<FleetSocketHandlers[H]> extends [infer P]
    ? Data extends P
      ? H
      : never
    : never;
}[keyof FleetSocketHandlers];

function openHandlers(call: string): FleetSocketHandlers {
  if (!fake.handlers || !fake.open) throw new Error(`fakeSocket.${call}: the socket is not open; render with { realtime: true } first`);
  return fake.handlers;
}

/**
 * What a component test uses to play the server. `renderComponent(..., { realtime: true })` opens the app's
 * socket the way the app does (the fleet store registers its handlers); `push` then delivers one event
 * through those real handlers, so a test sees what a user sees when the server pushes, not what a store
 * method does when called. (This module must not import a store: the socket module is mocked with it.)
 */
export const fakeSocket = {
  push<E extends keyof PushEvents>(event: E, data: PushEvents[E]): void {
    const deliver = openHandlers(`push("${event}")`)[PUSH_HANDLERS[event]] as (data: PushEvents[E]) => void;
    deliver(data);
  },
  /** The socket connects, or connects again: the app reloads what it may have missed. */
  connect(): void {
    openHandlers("connect()").onConnect();
  },
};

registerReset(() => fake.reset());
