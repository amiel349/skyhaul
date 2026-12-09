import { describe, expect, it } from "vitest";
import { liveStateFaketory } from "../../tests/faketories";
import { batteryBand, batteryView, linkChip } from "./status";

describe("status views", () => {
  it("keeps the battery bar inside 0..100 and says LOW and Link lost in words", () => {
    expect(batteryView(0)).toMatchObject({ width: 0, low: true, critical: true, text: "CRITICAL 0%" });
    expect(batteryView(15)).toMatchObject({ low: true, critical: false, text: "LOW 15%" });
    expect(batteryView(100)).toMatchObject({ width: 100, low: false, text: "100%" });
    expect(batteryView(140).width).toBe(100);
    expect(batteryView(null).text).toBe("No data");
    expect(linkChip({ id: "d", name: "d", state: liveStateFaketory.build({ link: "LOST" }) })).toMatchObject({
      state: "LOST",
      text: "Link lost",
    });
  });

  it("puts a battery level in the band under 20, 20 to 50, over 50, or unknown", () => {
    expect(batteryBand(19.9)).toBe("low");
    expect(batteryBand(20)).toBe("medium");
    expect(batteryBand(50)).toBe("medium");
    expect(batteryBand(50.1)).toBe("high");
    expect(batteryBand(null)).toBe("unknown");
    expect(batteryBand(undefined)).toBe("unknown");
  });
});
