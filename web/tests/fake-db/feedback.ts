// The fake feedback table behind POST, GET and DELETE /feedback (issue 230).
import type { components } from "../../src/api/types";
import type { Feedback } from "../../src/stores/feedback";
import { registerReset } from "../reset";

export const feedbackDb = {
  items: [] as Feedback[],
  /** The body of every POST /feedback, in order. */
  sent: [] as components["schemas"]["FeedbackCreate"][],
  add(...items: Feedback[]): void {
    this.items.push(...items);
  },
  reset(): void {
    this.items = [];
    this.sent = [];
  },
};
registerReset(() => feedbackDb.reset());
