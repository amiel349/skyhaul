// Fake sandbox table behind /sandbox, plus the switch the server has (SANDBOX_ENABLED). It is off by
// default, as in the local stack: then /sandbox and /auth/visitor are 404.
import type { components, Sandbox, SandboxStart } from "../../src/api/types";
import { sandboxFaketory } from "../faketories/sandbox";
import { registerReset } from "../reset";

export const sandboxDb = {
  enabled: false,
  /** The caller's most recent run; null means they never started one. */
  current: null as Sandbox | null,
  /** Runs started so far, so every one gets a new namespace. */
  runs: 0,
  /** The body of every POST /sandbox received (recorded before it is answered). */
  starts: [] as SandboxStart[],
  /** How many GET (with a session) and DELETE requests arrived. */
  reads: 0,
  stops: 0,
  /** The body of every POST /sandbox/faults received. */
  faults: [] as components["schemas"]["SandboxFault"][],
  /** The server's Turnstile site key (issue #314); null: no human check, GET /sandbox/challenge is 404. */
  siteKey: null as string | null,
  /** Every POST /auth/visitor received. */
  visitorRequests: [] as Array<{ body: string; contentType: string | null }>,
  /** Sandboxes are on for this test. */
  enable(current: Sandbox | null = null): void {
    this.enabled = true;
    this.current = current;
  },
  /** A new run, STARTING, with a namespace never used before. */
  create(options: SandboxStart): Sandbox {
    this.runs += 1;
    this.current = sandboxFaketory.build({
      namespace: sandboxFaketory.namespace(this.runs),
      state: "STARTING",
      drone_count: options.drone_count ?? 5,
      patrols: options.patrols ?? false,
    });
    return this.current;
  },
  /** What the server does on its own: move the current run on (also what sandbox.updated carries). */
  move(over: Partial<Sandbox>): Sandbox {
    if (!this.current) throw new Error("no sandbox to move");
    this.current = { ...this.current, ...over };
    return this.current;
  },
  reset(): void {
    this.enabled = false;
    this.current = null;
    this.runs = 0;
    this.starts = [];
    this.reads = 0;
    this.stops = 0;
    this.faults = [];
    this.siteKey = null;
    this.visitorRequests = [];
  },
};
registerReset(() => sandboxDb.reset());
