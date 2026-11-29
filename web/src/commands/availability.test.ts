import { describe, expect, it } from "vitest";
import { liveStateFaketory } from "../../tests/faketories";
import type { DroneLiveState } from "../api/types";
import { blockedReason } from "./availability";
import { COMMAND_TYPES } from "./payload";

const allowed = (over: Partial<DroneLiveState>) => {
  const state = liveStateFaketory.build(over);
  return COMMAND_TYPES.filter((type) => blockedReason(type, state, true) === null);
};

describe("blockedReason", () => {
  it.each([
    ["LANDED", ["ARM", "SET_SPEED"]],
    ["ARMED", ["TAKEOFF", "SET_SPEED"]],
    ["TAKING_OFF", ["GOTO", "RETURN_HOME", "LAND", "SET_SPEED"]],
    ["HOVERING", ["GOTO", "RETURN_HOME", "LAND", "SET_SPEED"]],
    ["FLYING", ["GOTO", "RETURN_HOME", "LAND", "SET_SPEED"]],
    ["RETURNING", ["GOTO", "RETURN_HOME", "LAND", "SET_SPEED"]],
    ["LANDING", ["GOTO", "RETURN_HOME", "LAND", "SET_SPEED"]],
  ] as const)("allows only what the simulator accepts when %s", (flight_state, expected) => {
    expect(allowed({ flight_state })).toEqual(expected);
  });

  it("refuses ARM below 15% and TAKEOFF, GOTO and SET_SPEED at or below 10%", () => {
    expect(allowed({ flight_state: "LANDED", battery_pct: 15 })).toContain("ARM");
    expect(allowed({ flight_state: "LANDED", battery_pct: 14.9 })).not.toContain("ARM");
    expect(allowed({ flight_state: "ARMED", battery_pct: 10.1 })).toEqual(["TAKEOFF", "SET_SPEED"]);
    expect(allowed({ flight_state: "ARMED", battery_pct: 10 })).toEqual([]);
    expect(allowed({ flight_state: "FLYING", battery_pct: 10 })).toEqual(["RETURN_HOME", "LAND"]);
  });

  it("gives the flight state reason before the battery one, like the simulator", () => {
    const state = liveStateFaketory.build({ flight_state: "LANDED", battery_pct: 5 });

    expect(blockedReason("TAKEOFF", state, true)).toBe("Arm the drone first");
  });

  it("blocks nothing when the state is missing, the link is lost or updates are not arriving", () => {
    const landed = liveStateFaketory.build({ flight_state: "LANDED", battery_pct: 5 });

    for (const type of COMMAND_TYPES) {
      expect(blockedReason(type, null, true)).toBeNull();
      expect(blockedReason(type, { ...landed, link: "LOST" }, true)).toBeNull();
      expect(blockedReason(type, landed, false)).toBeNull();
    }
    expect(allowed({ flight_state: null, battery_pct: null })).toEqual(COMMAND_TYPES);
  });

  it("does not block GOTO on a mission_id, which stays set after the mission ends", () => {
    expect(allowed({ flight_state: "HOVERING", mission_id: "6f1c1c2e-0000-4000-8000-000000000001" })).toContain("GOTO");
  });
});
