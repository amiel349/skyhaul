import { describe, expect, it } from "vitest";
import { advance, formatEta, REFRESH_MS, trackText } from "./display";

describe("formatEta", () => {
  it.each([
    [0, "arriving"],
    [14, "arriving"],
    [15, "under 1 min"],
    [59, "under 1 min"],
    [60, "about 1 min"],
    [240, "about 4 min"],
    [269, "about 4 min"],
    [270, "about 5 min"],
  ])("%i s reads %s", (seconds, text) => {
    expect(formatEta(seconds)).toBe(text);
  });
});

describe("advance", () => {
  it("starts a new track when nobody read the old one for a while", () => {
    const first = advance(undefined, "a", 100, 0);

    const later = advance(first, "a", 100, 600_000);

    expect(later.firstAt).toBe(600_000);
    expect(trackText(later)).toBe("about 2 min");
  });

  it("keeps the shown number for the same target until 15 s have passed", () => {
    const first = advance(undefined, "a", 240, 0);

    const soon = advance(first, "a", 200, REFRESH_MS - 1);
    const later = advance(first, "a", 200, REFRESH_MS);

    expect(soon.shownS).toBe(240);
    expect(later.shownS).toBe(200);
  });

  it("keeps the first estimate while the target is the same and restarts for a new target", () => {
    const first = advance(undefined, "a", 240, 0);

    const same = advance(advance(first, "a", 150, 30_000), "a", 100, 60_000);
    const other = advance(same, "b", 100, 61_000);

    expect(same.firstS).toBe(240);
    expect(other.firstS).toBe(100);
  });

  it("says delayed once the elapsed time passes the first estimate by 50%", () => {
    const first = advance(undefined, "a", 100, 0);

    const watched = [40_000, 80_000, 120_000, 130_000].reduce((track, at) => advance(track, "a", 60, at), first);
    const onTime = advance(watched, "a", 60, 150_000);
    const late = advance(watched, "a", 60, 151_000);

    expect(trackText(onTime)).toBe("about 1 min");
    expect(trackText(late)).toBe("delayed");
  });
});
