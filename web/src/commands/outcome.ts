// What came of a command, in words, for the places that show it right where it was sent (the command
// form, the alert's Go home). The log keeps its own compact rows.
import { humanize } from "../components/format";
import type { Command, CommandStatus, CommandType, DirectCommandType } from "../api/types";

/** The words a dispatcher uses for a command type: "Return home", not RETURN_HOME. */
export const COMMAND_LABEL: Record<DirectCommandType, string> = {
  ARM: "Arm",
  TAKEOFF: "Take off",
  GOTO: "Go to",
  RETURN_HOME: "Return home",
  LAND: "Land",
  SET_SPEED: "Set speed",
};

export const commandLabel = (type: CommandType): string =>
  type === "START_MISSION" ? "Start mission" : COMMAND_LABEL[type];

export const COMMAND_STATUS_LABEL: Record<CommandStatus, string> = {
  PENDING: "Queued",
  SENT: "Sent",
  ACKED: "Accepted",
  NACKED: "Rejected",
  TIMED_OUT: "No response",
  FAILED: "Not sent",
};

export function rejectionReason(reason: string | null): string {
  if (!reason) return "Reason unavailable";
  if (reason === "INJECTED") return "Simulated rejection";
  if (reason === "INVALID_STATE") return "Invalid flight state";
  if (reason === "BATTERY_TOO_LOW") return "Battery too low";
  return humanize(reason);
}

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
      const why = [command.nack_reason && rejectionReason(command.nack_reason), command.nack_detail].filter(Boolean).join(": ");
      return { text: `The drone refused ${name}. ${why}`.trim(), failed: true };
    }
    case "TIMED_OUT":
      return { text: `No reply from the drone to ${name}.`, failed: true };
    case "FAILED":
      return { text: `${name} was not sent to the drone.`, failed: true };
  }
}

export const FLY_TO_LABEL = "Arm, take off and go";

/** The first unfinished step is authoritative, even when replies arrive out of order. */
export function flyToOutcome(steps: readonly Command[]): Outcome {
  const index = steps.findIndex((step) => step.status !== "ACKED");
  const step = steps[index];
  if (!step) return { text: `The drone accepted ${FLY_TO_LABEL}.`, failed: false };
  const result = commandOutcome(step, commandLabel(step.type));
  if (step.status !== "NACKED") return result;
  const remaining = steps.slice(index + 1);
  if (remaining.length === 0 || !remaining.every((row) => row.status === "NACKED")) return result;
  const suffix = remaining.length === 1 ? "The remaining step was refused." : "The remaining steps were refused.";
  const separator = /[.!?]$/.test(result.text) ? " " : ". ";
  return { text: `${result.text}${separator}${suffix}`, failed: true };
}
