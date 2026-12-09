import { describe, expect, it } from "vitest";
import { formatAgo, formatExact, humanize, NO_DATA } from "./format";

// Clock times are in the machine's zone, so the fixtures are built from local fields, not UTC strings.
const local = (month: number, day: number, hour: number, minute: number, second = 0, year = 2026): string =>
  new Date(year, month - 1, day, hour, minute, second).toISOString();
const NOW = Date.parse(local(1, 15, 12, 0));

describe("formatAgo", () => {
  it.each([
    [local(1, 15, 11, 59, 55), "just now"],
    [local(1, 15, 11, 59, 51), "just now"],
    [local(1, 15, 11, 59, 50), "10 s ago"],
    [local(1, 15, 11, 59, 30), "30 s ago"],
    [local(1, 15, 11, 55), "5 min ago"],
    [local(1, 15, 11, 1), "59 min ago"],
    [local(1, 15, 9, 5), "09:05"],
    [local(1, 15, 12, 5), "just now"],
    [local(1, 14, 23, 59), "14 Jan 23:59"],
    [local(12, 8, 14, 5, 0, 2025), "8 Dec 2025 14:05"],
  ])("writes %s as %s", (iso, text) => {
    expect(formatAgo(iso, NOW)).toBe(text);
  });

  it("says there is no data for a missing or invalid time", () => {
    expect(formatAgo(null, NOW)).toBe(NO_DATA);
    expect(formatAgo("not a time", NOW)).toBe(NO_DATA);
  });
});

describe("formatExact", () => {
  it("gives the time in UTC and in the local zone", () => {
    const exact = formatExact("2026-01-02T12:00:10Z");

    expect(exact?.utc).toBe("2026-01-02 12:00:10 UTC");
    expect(exact?.local).toMatch(/^2026-01-0[1-3] \d\d:\d\d:\d\d/);
  });

  it("returns nothing for a missing or invalid time", () => {
    expect(formatExact(undefined)).toBeNull();
    expect(formatExact("nope")).toBeNull();
  });
});

describe("humanize", () => {
  it("turns an enum into a sentence-case word", () => {
    expect(humanize("TAKING_OFF")).toBe("Taking off");
    expect(humanize("ACTIVE")).toBe("Active");
  });
});
