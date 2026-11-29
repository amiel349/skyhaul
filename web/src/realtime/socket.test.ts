import { describe, expect, it, vi } from "vitest";

const io = vi.hoisted(() =>
  vi.fn(() => ({ on: vi.fn(), disconnect: vi.fn(), removeAllListeners: vi.fn() })),
);
vi.mock("socket.io-client", () => ({ io }));

import { openFleetSocket } from "./socket";

describe("fleet socket", () => {
  it("sends the token in auth, never in the URL", () => {
    openFleetSocket(() => "tok-1", {
      onConnect: vi.fn(),
      onDisconnect: vi.fn(),
      onDroneState: vi.fn(),
      onCommandUpdated: vi.fn(),
      onAlertRaised: vi.fn(),
      onAlertUpdated: vi.fn(),
      onAlertRemoved: vi.fn(),
      onAuthError: vi.fn(),
    });

    const [target, options] = io.mock.calls[0] as unknown as [
      string,
      { auth: (cb: (data: unknown) => void) => void },
    ];
    expect(target).toBe("/fleet");
    expect(target).not.toContain("tok-1");
    const cb = vi.fn();
    options.auth(cb);
    expect(cb).toHaveBeenCalledWith({ token: "tok-1" });
  });

  it("passes command.updated events to the handler", () => {
    const on = vi.fn();
    io.mockReturnValueOnce({ on, disconnect: vi.fn(), removeAllListeners: vi.fn() });
    const onCommandUpdated = vi.fn();
    openFleetSocket(() => "tok-1", {
      onConnect: vi.fn(),
      onDisconnect: vi.fn(),
      onDroneState: vi.fn(),
      onCommandUpdated,
      onAlertRaised: vi.fn(),
      onAlertUpdated: vi.fn(),
      onAlertRemoved: vi.fn(),
      onAuthError: vi.fn(),
    });

    expect(on).toHaveBeenCalledWith("command.updated", onCommandUpdated);
  });

  it("passes alert.raised, alert.updated and alert.removed events to their handlers", () => {
    const on = vi.fn();
    io.mockReturnValueOnce({ on, disconnect: vi.fn(), removeAllListeners: vi.fn() });
    const onAlertRaised = vi.fn();
    const onAlertUpdated = vi.fn();
    const onAlertRemoved = vi.fn();
    openFleetSocket(() => "tok-1", {
      onConnect: vi.fn(),
      onDisconnect: vi.fn(),
      onDroneState: vi.fn(),
      onCommandUpdated: vi.fn(),
      onAlertRaised,
      onAlertUpdated,
      onAlertRemoved,
      onAuthError: vi.fn(),
    });

    expect(on).toHaveBeenCalledWith("alert.raised", onAlertRaised);
    expect(on).toHaveBeenCalledWith("alert.updated", onAlertUpdated);
    expect(on).toHaveBeenCalledWith("alert.removed", onAlertRemoved);
  });
});
