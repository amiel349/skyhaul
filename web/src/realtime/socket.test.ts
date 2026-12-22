import { describe, expect, it, vi } from "vitest";

const io = vi.hoisted(() =>
  vi.fn(() => ({ on: vi.fn(), disconnect: vi.fn(), removeAllListeners: vi.fn() })),
);
vi.mock("socket.io-client", () => ({ io }));

import contract from "../../../contracts/openapi/fleet-api.v1.json";
import { closeFleetSocket as closeFake, fakeSocket, openFleetSocket as openFake, PUSH_HANDLERS, PUSH_SCHEMAS } from "../../tests/fake-socket";
import { openFleetSocket, type FleetSocketHandlers } from "./socket";

describe("fleet socket", () => {
  it("sends the token in auth, never in the URL", () => {
    openFleetSocket(() => "tok-1", {
      onConnect: vi.fn(),
      onDisconnect: vi.fn(),
      onDroneState: vi.fn(),
      onCommandUpdated: vi.fn(),
      onMissionUpdated: vi.fn(),
      onMissionRemoved: vi.fn(),
      onAlertRaised: vi.fn(),
      onAlertUpdated: vi.fn(),
      onAlertRemoved: vi.fn(),
      onSandboxUpdated: vi.fn(),
      onSandboxRequired: vi.fn(),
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
      onMissionUpdated: vi.fn(),
      onMissionRemoved: vi.fn(),
      onAlertRaised: vi.fn(),
      onAlertUpdated: vi.fn(),
      onAlertRemoved: vi.fn(),
      onSandboxUpdated: vi.fn(),
      onSandboxRequired: vi.fn(),
      onAuthError: vi.fn(),
    });

    expect(on).toHaveBeenCalledWith("command.updated", onCommandUpdated);
  });

  it("passes mission.updated events to the handler", () => {
    const on = vi.fn();
    io.mockReturnValueOnce({ on, disconnect: vi.fn(), removeAllListeners: vi.fn() });
    const onMissionUpdated = vi.fn();
    openFleetSocket(() => "tok-1", {
      onConnect: vi.fn(),
      onDisconnect: vi.fn(),
      onDroneState: vi.fn(),
      onCommandUpdated: vi.fn(),
      onMissionUpdated,
      onMissionRemoved: vi.fn(),
      onAlertRaised: vi.fn(),
      onAlertUpdated: vi.fn(),
      onAlertRemoved: vi.fn(),
      onSandboxUpdated: vi.fn(),
      onSandboxRequired: vi.fn(),
      onAuthError: vi.fn(),
    });

    expect(on).toHaveBeenCalledWith("mission.updated", onMissionUpdated);
  });

  it("passes mission.removed events to the handler", () => {
    const on = vi.fn();
    io.mockReturnValueOnce({ on, disconnect: vi.fn(), removeAllListeners: vi.fn() });
    const onMissionRemoved = vi.fn();
    openFleetSocket(() => "tok-1", {
      onConnect: vi.fn(),
      onDisconnect: vi.fn(),
      onDroneState: vi.fn(),
      onCommandUpdated: vi.fn(),
      onMissionUpdated: vi.fn(),
      onMissionRemoved,
      onAlertRaised: vi.fn(),
      onAlertUpdated: vi.fn(),
      onAlertRemoved: vi.fn(),
      onSandboxUpdated: vi.fn(),
      onSandboxRequired: vi.fn(),
      onAuthError: vi.fn(),
    });

    expect(on).toHaveBeenCalledWith("mission.removed", onMissionRemoved);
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
      onMissionUpdated: vi.fn(),
      onMissionRemoved: vi.fn(),
      onAlertRaised,
      onAlertUpdated,
      onAlertRemoved,
      onSandboxUpdated: vi.fn(),
      onSandboxRequired: vi.fn(),
      onAuthError: vi.fn(),
    });

    expect(on).toHaveBeenCalledWith("alert.raised", onAlertRaised);
    expect(on).toHaveBeenCalledWith("alert.updated", onAlertUpdated);
    expect(on).toHaveBeenCalledWith("alert.removed", onAlertRemoved);
  });

  it("passes sandbox.updated on, and treats sandbox_required as a missing sandbox, not a bad session", () => {
    const on = vi.fn();
    const disconnect = vi.fn();
    io.mockReturnValueOnce({ on, disconnect, removeAllListeners: vi.fn() });
    const onSandboxUpdated = vi.fn();
    const onSandboxRequired = vi.fn();
    const onAuthError = vi.fn();
    openFleetSocket(() => "tok-1", {
      onConnect: vi.fn(),
      onDisconnect: vi.fn(),
      onDroneState: vi.fn(),
      onCommandUpdated: vi.fn(),
      onMissionUpdated: vi.fn(),
      onMissionRemoved: vi.fn(),
      onAlertRaised: vi.fn(),
      onAlertUpdated: vi.fn(),
      onAlertRemoved: vi.fn(),
      onSandboxUpdated,
      onSandboxRequired,
      onAuthError,
    });
    const connectError = on.mock.calls.find(([name]) => name === "connect_error")?.[1] as (error: Error) => void;

    connectError(new Error("sandbox_required"));

    expect(on).toHaveBeenCalledWith("sandbox.updated", onSandboxUpdated);
    expect(onSandboxRequired).toHaveBeenCalled();
    expect(onAuthError).not.toHaveBeenCalled();
    expect(disconnect).not.toHaveBeenCalled();
  });

  it("listens to exactly the spec's server events, each with the handler the tests' fake socket uses", () => {
    const on = vi.fn();
    io.mockReturnValueOnce({ on, disconnect: vi.fn(), removeAllListeners: vi.fn() });
    const handlers: FleetSocketHandlers = {
      onConnect: vi.fn(),
      onDisconnect: vi.fn(),
      onDroneState: vi.fn(),
      onCommandUpdated: vi.fn(),
      onMissionUpdated: vi.fn(),
      onMissionRemoved: vi.fn(),
      onAlertRaised: vi.fn(),
      onAlertUpdated: vi.fn(),
      onAlertRemoved: vi.fn(),
      onSandboxUpdated: vi.fn(),
      onSandboxRequired: vi.fn(),
      onAuthError: vi.fn(),
    };
    openFleetSocket(() => "tok-1", handlers);
    const socketIoOwn = ["connect", "disconnect", "connect_error"];
    const listened = on.mock.calls.filter(([name]) => !socketIoOwn.includes(name as string));
    const serverEvents = contract["x-socketio"].server_events;
    const specEvents = Object.keys(serverEvents).sort();

    expect(listened.map(([name]) => name as string).sort()).toEqual(specEvents);
    expect(Object.keys(PUSH_HANDLERS).sort()).toEqual(specEvents);
    for (const [event, handler] of Object.entries(PUSH_HANDLERS)) {
      expect(on).toHaveBeenCalledWith(event, handlers[handler]);
    }
    const payloads = Object.entries(PUSH_SCHEMAS).map(([event, name]) => [event, { $ref: `#/components/schemas/${name}` }]);
    expect(Object.fromEntries(payloads)).toEqual(serverEvents);
  });

  it("the tests' fake socket delivers nothing after it is closed, like the real one", () => {
    const onConnect = vi.fn();
    openFake(() => "tok-1", { onConnect } as unknown as FleetSocketHandlers);
    fakeSocket.connect();
    closeFake();

    expect(() => fakeSocket.connect()).toThrow("the socket is not open");
    expect(onConnect).toHaveBeenCalledTimes(1);
  });
});
