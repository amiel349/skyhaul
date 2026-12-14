import { describe, expect, it } from "vitest";
import { commandFaketory, liveStateFaketory } from "../../tests/faketories";
import type { Command } from "../api/types";
import { activeGoto } from "./activeGoto";

const POINT = { lat: 32.03, lon: 34.81 };
const flying = liveStateFaketory.build({ flight_state: "FLYING", target: POINT });
const goTo = commandFaketory.build({ type: "GOTO", status: "ACKED", payload: POINT as unknown as Command["payload"] });

describe("activeGoto", () => {
  it("keeps the accepted destination after a speed change or a refused redirect", () => {
    const speed = commandFaketory.build({ type: "SET_SPEED", status: "ACKED" });
    const refused = commandFaketory.build({ type: "GOTO", status: "NACKED" });
    expect(activeGoto(flying, [speed, refused, goTo])).toEqual(POINT);
  });

  it("does not resurrect an old Go to after a later flight command is accepted", () => {
    const home = commandFaketory.build({ type: "RETURN_HOME", status: "ACKED" });
    expect(activeGoto(flying, [home, goTo])).toBeNull();
  });

  it.each([
    { flight_state: "HOVERING", target: null },
    { flight_state: "LANDED", target: null },
    { flight_state: "RETURNING" },
    { mission_id: "m1" },
    { link: "LOST" },
    { target: { lat: 32.05, lon: 34.81 } },
  ] as const)("omits the marker when the telemetry is %j", (over) => {
    expect(activeGoto({ ...flying, ...over }, [goTo])).toBeNull();
  });
});
