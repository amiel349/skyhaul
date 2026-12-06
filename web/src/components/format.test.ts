import { describe, expect, it } from "vitest";
import { formatAgo, NO_DATA } from "./format";

const NOW = Date.parse("2026-01-02T12:00:00Z");

describe("formatAgo", () => {
  it.each([
    ["2026-01-02T11:59:58Z", "just now"],
    ["2026-01-02T11:59:30Z", "30 s ago"],
    ["2026-01-02T11:55:00Z", "5 min ago"],
    ["2026-01-02T09:00:00Z", "3 h ago"],
    ["2025-12-30T12:00:00Z", "3 d ago"],
    ["2026-01-02T12:05:00Z", "just now"],
  ])("writes %s as %s", (iso, text) => {
    expect(formatAgo(iso, NOW)).toBe(text);
  });

  it("says there is no data for a missing or invalid time", () => {
    expect(formatAgo(null, NOW)).toBe(NO_DATA);
    expect(formatAgo("not a time", NOW)).toBe(NO_DATA);
  });
});
