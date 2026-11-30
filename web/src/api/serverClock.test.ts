import { afterEach, describe, expect, it, vi } from "vitest";
import { noteServerDate, resetServerClock, serverNow } from "./serverClock";

const answer = (date?: string) => new Response(null, date ? { headers: { Date: date } } : undefined);

afterEach(() => {
  resetServerClock();
  vi.useRealTimers();
});

describe("server clock", () => {
  it("follows the Date header when the local clock is wrong, and keeps it when an answer has none", () => {
    vi.useFakeTimers({ now: Date.parse("2026-01-01T12:07:00Z") }); // 7 minutes fast

    noteServerDate(answer("Thu, 01 Jan 2026 12:00:00 GMT"));
    noteServerDate(answer());
    vi.advanceTimersByTime(10_000);

    expect(serverNow()).toBe(Date.parse("2026-01-01T12:00:10.500Z"));
  });
});
