// What came of a command, in words, for the places that show it right where it was sent (the command
// form, the alert's Go home). The log keeps its own compact rows.
import type { Command, DirectCommandType } from "../api/types";

/** The words a dispatcher uses for a command type: "Return home", not RETURN_HOME. */
export const COMMAND_LABEL: Record<DirectCommandType, string> = {
  ARM: "Arm",
  TAKEOFF: "Take off",
  GOTO: "Go to",
  RETURN_HOME: "Return home",
  LAND: "Land",
  SET_SPEED: "Set speed",
};

export interface Outcome {
  text: string;
  failed: boolean;
}

/** The latest state of a command: waiting, accepted, or why not. `name` is the label of its type. */
export function commandOutcome(command: Command, name: string): Outcome {
  switch (command.status) {
    case "PENDING":
    case "SENT":
      return { text: `${name} sent. Waiting for the drone.`, failed: false };
    case "ACKED":
      return { text: `The drone accepted ${name}.`, failed: false };
    case "NACKED": {
      if (command.nack_reason === "INJECTED") return { text: `Demo fault rejected ${name}.`, failed: true };
      // The reason and detail are drone text: the caller interpolates the result, never renders it as HTML.
      const why = [command.nack_reason, command.nack_detail].filter(Boolean).join(": ");
      return { text: `The drone refused ${name}. ${why}`.trim(), failed: true };
    }
    case "TIMED_OUT":
      return { text: `No reply from the drone to ${name}.`, failed: true };
    case "FAILED":
      return { text: `${name} was not sent to the drone.`, failed: true };
  }
}
