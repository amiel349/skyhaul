import { describe, expect, it } from "vitest";
import { removeStep } from "./removeStep";

describe("removeStep", () => {
  it("passes a success through", () => {
    expect(removeStep({ ok: true })).toEqual({ ok: true });
  });

  it("keeps the message of an ordinary failure and does not call it a rate limit", () => {
    expect(removeStep({ ok: false, message: "Not allowed" })).toEqual({ ok: false, message: "Not allowed" });
  });

  it("reads a 429 with its wait as a rate limit", () => {
    expect(removeStep({ ok: false, message: "Too many requests, wait 12 s" })).toMatchObject({
      rateLimited: true,
      retryAfterS: 12,
    });
  });

  it("reads a 429 without a wait as a rate limit with no wait", () => {
    expect(removeStep({ ok: false, message: "Too many requests, wait" })).toMatchObject({ rateLimited: true });
  });
});
