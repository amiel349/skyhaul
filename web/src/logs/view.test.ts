import { describe, expect, it } from "vitest";
import { dataSummary, dataText, durationText, hasSeveralNamespaces, isUuid, toUtcIso } from "./view";

describe("toUtcIso", () => {
  it("reads a datetime-local value as UTC", () => {
    expect(toUtcIso("2026-01-01T10:30")).toBe("2026-01-01T10:30:00.000Z");
  });

  it("keeps seconds when the field has them", () => {
    expect(toUtcIso("2026-01-01T10:30:15")).toBe("2026-01-01T10:30:15.000Z");
  });

  it.each(["", "not a time"])("is no filter for %j", (value) => {
    expect(toUtcIso(value)).toBeUndefined();
  });
});

describe("isUuid", () => {
  it("accepts a whole id and refuses half of one", () => {
    expect(isUuid("00000000-0000-4000-8000-0000000000b1")).toBe(true);
    expect(isUuid("00000000-0000")).toBe(false);
  });
});

describe("durationText", () => {
  it("is milliseconds, or a dash before a reply", () => {
    expect(durationText(120)).toBe("120 ms");
    expect(durationText(0)).toBe("0 ms");
    expect(durationText(null)).toBe("—");
  });
});

describe("dataText", () => {
  it("writes key and value pairs on one line", () => {
    expect(dataText({ from: "ACTIVE", to: "COMPLETED" })).toBe("from ACTIVE, to COMPLETED");
  });

  it("counts a list and writes an object as JSON", () => {
    expect(dataText({ waypoints: [1, 2, 3], at: { lat: 1 } })).toBe('waypoints 3 items, at {"lat":1}');
  });

  it("is a dash when there is no data", () => {
    expect(dataText({})).toBe("—");
  });
});

describe("dataSummary", () => {
  it("cuts a long text with an ellipsis, and leaves a short one whole", () => {
    expect(dataSummary({ a: "x".repeat(100) }, 10)).toBe("a xxxxxxx…");
    expect(dataSummary({ a: "b" }, 10)).toBe("a b");
  });
});

describe("hasSeveralNamespaces", () => {
  it("is true only for more than one namespace", () => {
    expect(hasSeveralNamespaces([])).toBe(false);
    expect(hasSeveralNamespaces([{ namespace: "a" }, { namespace: "a" }])).toBe(false);
    expect(hasSeveralNamespaces([{ namespace: "a" }, { namespace: "b" }])).toBe(true);
  });
});
