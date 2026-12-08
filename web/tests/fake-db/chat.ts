import type { components } from "@contracts/api/copilot-api.v1";
import { registerReset } from "../reset";

export const chatDb = {
  messages: [] as components["schemas"]["Message"][],
  confirms: [] as string[],
  /** How many times the client asked for a new chat (DELETE /conversation). */
  cleared: 0,
  reset(): void {
    this.messages = [];
    this.confirms = [];
    this.cleared = 0;
  },
};
registerReset(() => chatDb.reset());
