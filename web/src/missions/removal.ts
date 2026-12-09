// What the confirmation of a mission delete says, for the list row and the page alike. Plain text.
import type { Mission } from "../api/types";
import { isFinal } from "../stores/missions";
import { missionTitle } from "./title";

/** Shown next to a disabled Delete on a live mission. */
export const ABORT_FIRST = "Abort the mission before deleting it";
/** Said when the mission was removed by someone else while its delete dialog was open. */
export const REMOVED_ELSEWHERE = "This mission was already removed";

/** `name` is the title as shown (with the drone's name); `droneName` is set when the mission is a plan that waits to launch when that drone lands. */
export function removalText(mission: Mission, droneName: string | null, name: string = missionTitle(mission)): string {
  const title = `"${name}"`;
  const tail = "It is removed for everyone and its history is hidden.";
  if (droneName !== null) return `${title} has not been launched. Deleting it also cancels the launch that waits for ${droneName} to land. ${tail}`;
  if (mission.state === "PLANNED") return `${title} has not been launched. ${tail}`;
  if (isFinal(mission.state)) return `${title} is finished. ${tail}`;
  return `${title} is live. Abort it first.`;
}
