// Fake log tables behind GET /commands and GET /mission-events (read-only, so nothing here changes by itself).
import type { CommandLogEntry, MissionEventLogEntry } from "../../src/api/types";
import { registerReset } from "../reset";

export const logsDb = {
  commands: [] as CommandLogEntry[],
  events: [] as MissionEventLogEntry[],
  /** The query string of every GET /commands, in order. */
  listedCommands: [] as URLSearchParams[],
  /** The query string of every GET /mission-events, in order. */
  listedEvents: [] as URLSearchParams[],
  addCommands(...commands: CommandLogEntry[]): void {
    this.commands.push(...commands);
  },
  addEvents(...events: MissionEventLogEntry[]): void {
    this.events.push(...events);
  },
  reset(): void {
    this.commands = [];
    this.events = [];
    this.listedCommands = [];
    this.listedEvents = [];
  },
};
registerReset(() => logsDb.reset());
