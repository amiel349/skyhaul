import { chatEndpoints } from "./chat";
import { alertEndpoints } from "./alerts";
import { authEndpoints } from "./auth";
import { commandEndpoints } from "./commands";
import { droneEndpoints } from "./drones";
import { feedbackEndpoints } from "./feedback";
import { logEndpoints } from "./logs";
import { missionEndpoints } from "./missions";
import { sandboxEndpoints } from "./sandbox";

export { chatEndpoints, alertEndpoints, authEndpoints, commandEndpoints, droneEndpoints, feedbackEndpoints, logEndpoints, missionEndpoints, sandboxEndpoints };
export type { RespondWithOptions } from "./commands";

/** The happy-path handlers of every domain; the browser setup registers them for each test. */
export const fakeEndpoints = [
  ...chatEndpoints.happyPath,
  ...droneEndpoints.happyPath,
  ...commandEndpoints.happyPath,
  ...alertEndpoints.happyPath,
  ...authEndpoints.happyPath,
  ...sandboxEndpoints.happyPath,
  ...missionEndpoints.happyPath,
  ...logEndpoints.happyPath,
  ...feedbackEndpoints.happyPath,
];
