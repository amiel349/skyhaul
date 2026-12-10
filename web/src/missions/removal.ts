// What the confirmation of a mission delete says, for the list row and the page alike. Plain text.
import type { Mission } from "../api/types";
import { isFinal } from "../stores/missions";
import { missionTitle } from "./title";

/** Shown next to a disabled Delete on a live mission. */
export const ABORT_FIRST = "Abort the mission before deleting it";
/** Said when the mission was removed by someone else while its delete dialog was open. */
export const REMOVED_ELSEWHERE = "This mission was already removed";

/** The quoted title, then the rest of the sentence, so the dialog can name the target in bold. */
export function removalParts(
  mission: Mission,
  droneName: string | null,
  name: string = missionTitle(mission),
): { target: string; rest: string } {
  const target = `"${name}"`;
  const tail = "It is removed for everyone and its history is hidden.";
  if (droneName !== null) {
    return {
      target,
      rest: `has not been launched. Deleting it also cancels the launch that waits for ${droneName} to land. ${tail}`,
    };
  }
  if (mission.state === "PLANNED") return { target, rest: `has not been launched. ${tail}` };
  if (isFinal(mission.state)) return { target, rest: `is finished. ${tail}` };
  return { target, rest: "is live. Abort it first." };
}

/** `name` is the title as shown (with the drone's name); `droneName` is set when the mission is a plan that waits to launch when that drone lands. */
export function removalText(mission: Mission, droneName: string | null, name: string = missionTitle(mission)): string {
  const { target, rest } = removalParts(mission, droneName, name);
  return `${target} ${rest}`;
}
