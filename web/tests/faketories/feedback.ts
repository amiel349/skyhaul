import type { Feedback } from "../../src/stores/feedback";

let next = 1;

export const feedbackFaketory = {
  /** One stored feedback as GET /feedback lists it: a visitor's 4 out of 5 with a short message. */
  build(over: Partial<Feedback> = {}): Feedback {
    const n = next++;
    return {
      id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
      created_at: "2026-01-01T00:00:00Z",
      rating: 4,
      message: "Nice demo",
      role: "visitor",
      context: { route: "fleet", app_version: null, copilot_mode: "simple", sandbox_state: "RUNNING" },
      ...over,
    };
  },
};
