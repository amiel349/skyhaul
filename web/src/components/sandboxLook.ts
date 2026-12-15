// The words for the state of a visitor's simulation: the welcome card over the map (SandboxWelcome)
// and the fleet list's empty state for every other state.
import type { components } from "../api/types";
import type { ScreenKind } from "../stores/sandbox";
import type { IconName } from "./AppIcon.vue";

type RunError = components["schemas"]["SandboxError"];
const WHY: Record<RunError, string> = {
  heartbeat_timeout: "A drone did not report in time.",
  simulator_error: "The simulator could not run it.",
  operation_timeout: "It took too long to start or stop.",
  idle_expired: "It ended after a while without activity.",
  simulator_lost: "The simulator stopped responding.",
};

export interface SandboxLook {
  title: string;
  text: string;
  icon: IconName;
  /** The label of the button that tries or starts again; none while something is under way. */
  action?: string;
}

/** A visitor with no live run: nothing starts until they press the button (bots hold no slots). */
export const WELCOME: SandboxLook = {
  title: "Fly a drone fleet",
  text: "A private simulation with five drones, just for you. Nothing to install, no sign-up.",
  icon: "send",
  action: "Start simulation",
};

export function sandboxLook(kind: ScreenKind | null, error: RunError | null, message: string): SandboxLook | null {
  switch (kind) {
    case null:
      return null;
    case "welcome":
      return WELCOME;
    case "starting":
      return {
        title: "Starting your simulation",
        text: "Your drones are on the way. This usually takes a few seconds.",
        icon: "refresh",
      };
    case "stopping":
      return { title: "Stopping your simulation", text: "Removing its drones.", icon: "refresh" };
    case "stopped":
      return {
        title: "Simulation stopped",
        text: error ? WHY[error] : "Nothing is running.",
        icon: "info",
        action: "Start again",
      };
    case "failed":
      return {
        title: "Simulation failed",
        text: error ? WHY[error] : "Something went wrong.",
        icon: "alert",
        action: "Start again",
      };
    case "busy":
      return { title: "The demo is busy", text: message, icon: "alert", action: "Try again" };
    case "daily_limit":
      return { title: "Daily simulation limit reached", text: message, icon: "info" };
    case "error":
      return { title: "No simulation", text: message, icon: "alert", action: "Try again" };
  }
  return null;
}

/** The look as one line, for a place with room for a single sentence. */
export function sandboxLine(look: SandboxLook): string {
  return look.text ? `${look.title}. ${look.text}` : look.title;
}
