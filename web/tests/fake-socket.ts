// Stands in for realtime/socket.ts: tests drive the handlers the fleet store registered.
// Use it with: vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));
import type { FleetSocketHandlers } from "../src/realtime/socket";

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
