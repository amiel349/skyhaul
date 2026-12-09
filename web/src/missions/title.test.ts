import { describe, expect, it } from "vitest";
import { missionFaketory } from "../../tests/faketories";
import { missionTitle } from "./title";

describe("missionTitle", () => {
  it("is the name when the mission has one", () => {
    expect(missionTitle(missionFaketory.build({ name: "Harbour run" }), "Alpha")).toBe("Harbour run");
  });

  it("is the drone's name and the number of stops when there is no name", () => {
    const mission = missionFaketory.build({ name: null, waypoints: missionFaketory.waypoints(12) });

    expect(missionTitle(mission, "Sandbox drone 5")).toBe("Sandbox drone 5 · 12 stops");
  });

  it("says one stop in the singular", () => {
    const mission = missionFaketory.build({ name: null, waypoints: missionFaketory.waypoints(1) });

    expect(missionTitle(mission, "Alpha")).toBe("Alpha · 1 stop");
  });

  it("falls back to the drone's id while its name is not known, and never to coordinates", () => {
    const mission = missionFaketory.build({ name: null, drone_id: "d9" });

    expect(missionTitle(mission)).toBe("d9 · 2 stops");
  });
});
