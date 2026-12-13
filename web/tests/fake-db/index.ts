import { chatDb } from "./chat";
import { alertsDb } from "./alerts";
import { commandsDb } from "./commands";
import { dronesDb } from "./drones";
import { feedbackDb } from "./feedback";
import { logsDb } from "./logs";
import { missionsDb } from "./missions";
import { sandboxDb } from "./sandbox";
import { sessionsDb } from "./sessions";
import { usersDb } from "./users";

export type { SentRequest } from "./commands";

/** Every fake table. Each one registers its own reset(), which the browser setup runs after each test. */
export const fakeDb = { chat: chatDb, drones: dronesDb, commands: commandsDb, users: usersDb, alerts: alertsDb, sessions: sessionsDb, sandbox: sandboxDb, missions: missionsDb, logs: logsDb, feedback: feedbackDb };
