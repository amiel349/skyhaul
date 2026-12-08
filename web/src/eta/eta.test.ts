import { describe, expect, it } from "vitest";
import cases from "../../../contracts/eta/cases.json";
import { estimate, roundHalfUp, type Trip } from "./eta";

const { tolerance_s } = cases.constants;

describe("estimate against the shared vectors (contracts/eta/cases.json)", () => {
  it.each(cases.cases)("$name", ({ input, expected }) => {
    const result = estimate(input as Trip);

    if (expected.eta_s === null) expect(result.eta_s).toBeNull();
    else expect(Math.abs((result.eta_s ?? Infinity) - expected.eta_s)).toBeLessThanOrEqual(tolerance_s);
    expect(result.stops_s).toHaveLength(expected.stops_s.length);
    expected.stops_s.forEach((stop, i) => expect(Math.abs((result.stops_s[i] ?? Infinity) - stop)).toBeLessThanOrEqual(tolerance_s));
    expect(result.battery_warning).toBe(expected.battery_warning);
  });
});

describe("estimate edge rules", () => {
  const base = cases.cases[0]!.input as Trip;

  it("rounds half up, not half to even", () => {
    expect([roundHalfUp(0.5), roundHalfUp(1.5), roundHalfUp(2.5)]).toEqual([1, 2, 3]);
  });

  it("gives no estimate for a speed that is not positive", () => {
    expect(estimate({ ...base, cruise_mps: 0 }).eta_s).toBeNull();
  });

  it("gives no estimate for a ground start without a takeoff altitude", () => {
    expect(estimate({ ...base, flight_state: "LANDED", takeoff_altitude_m: null }).eta_s).toBeNull();
  });
});
