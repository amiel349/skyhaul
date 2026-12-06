import { describe, expect, it } from "vitest";
import { runBulk, type Step } from "./bulkRun";

const ok: Step = { ok: true };
const fail = (message: string): Step => ({ ok: false, message });
const answers = (map: Record<string, Step>) => (id: string) => Promise.resolve(map[id] ?? ok);

describe("runBulk", () => {
  it("reports every id that went through", async () => {
    const outcome = await runBulk("Removed", "remove", "drone", ["a", "b"], answers({}));

    expect(outcome).toEqual({ done: ["a", "b"], text: "Removed 2 drones.", failed: false });
  });

  it("uses the singular for one", async () => {
    const outcome = await runBulk("Removed", "remove", "drone", ["a"], answers({}));

    expect(outcome.text).toBe("Removed 1 drone.");
  });

  it("goes on after a failure, counts it and names each distinct reason once", async () => {
    const outcome = await runBulk(
      "Removed",
      "remove",
      "alert",
      ["a", "b", "c", "d"],
      answers({ a: fail("Not allowed"), c: fail("Not allowed"), d: fail("Gone") }),
    );

    expect(outcome.done).toEqual(["b"]);
    expect(outcome.text).toBe("Removed 1 of 4 alerts. Could not remove 3: Not allowed; Gone.");
    expect(outcome.failed).toBe(true);
  });

  it("stops at the first 429, calls nothing after it and says how long to wait", async () => {
    const called: string[] = [];
    const step = (id: string): Promise<Step> => {
      called.push(id);
      return Promise.resolve(id === "b" ? { ok: false, message: "Too many", rateLimited: true, retryAfterS: 12 } : ok);
    };

    const outcome = await runBulk("Removed", "remove", "drone", ["a", "b", "c", "d"], step);

    expect(called).toEqual(["a", "b"]);
    expect(outcome.done).toEqual(["a"]);
    expect(outcome.text).toBe("Removed 1 of 4 drones. Stopped at the rate limit: 3 not attempted. Wait 12 s.");
  });

  it("says to try again shortly when the 429 names no wait", async () => {
    const outcome = await runBulk("Removed", "remove", "drone", ["a"], () =>
      Promise.resolve({ ok: false, message: "x", rateLimited: true }),
    );

    expect(outcome.text).toBe("Removed 0 of 1 drone. Stopped at the rate limit: 1 not attempted. Try again shortly.");
  });

  it("runs the calls one after the other", async () => {
    let running = 0;
    let most = 0;
    const step = async (): Promise<Step> => {
      running += 1;
      most = Math.max(most, running);
      await Promise.resolve();
      running -= 1;
      return ok;
    };

    await runBulk("Removed", "remove", "drone", ["a", "b", "c"], step);

    expect(most).toBe(1);
  });
});
