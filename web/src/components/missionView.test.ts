import { describe, expect, it } from "vitest";
import { missionFaketory } from "../../tests/faketories";
import { missionTitle } from "./missionView";

describe("missionTitle", () => {
  it("is the name when the mission has one", () => {
    expect(missionTitle(missionFaketory.build({ name: "Harbour run" }))).toBe("Harbour run");
  });

  it("is the last waypoint's coordinates when there is no name", () => {
    const mission = missionFaketory.build({ name: null, waypoints: missionFaketory.waypoints(2) });

    expect(missionTitle(mission)).toBe("Mission to 32.02000, 34.80000");
  });
});
