import type { components } from "@contracts/api/copilot-api.v1";
import { registerReset } from "../reset";

export const chatDb = {
  messages: [] as components["schemas"]["Message"][],
  confirms: [] as string[],
  reset(): void {
    this.messages = [];
    this.confirms = [];
  },
};
registerReset(() => chatDb.reset());
