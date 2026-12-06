// Pure helpers of the Logs page: what the filters mean and how an entry is written as plain text.
import type { CommandStatus, CommandType, MissionEventKind } from "../api/types";
import type { Tone } from "../components/status";

// Records, not arrays: a new value in the contract fails the type check here until it is listed.
const COMMAND_TYPE_SET: Record<CommandType, true> = {
  ARM: true,
  TAKEOFF: true,
  GOTO: true,
  RETURN_HOME: true,
  LAND: true,
  SET_SPEED: true,
  START_MISSION: true,
};
const COMMAND_STATUS_SET: Record<CommandStatus, true> = {
  PENDING: true,
  SENT: true,
  ACKED: true,
  NACKED: true,
  TIMED_OUT: true,
  FAILED: true,
};
const EVENT_KIND_SET: Record<MissionEventKind, true> = {
  created: true,
  state_changed: true,
  command: true,
  status: true,
  renamed: true,
};
export const COMMAND_TYPES = Object.keys(COMMAND_TYPE_SET) as CommandType[];
export const COMMAND_STATUSES = Object.keys(COMMAND_STATUS_SET) as CommandStatus[];
export const EVENT_KINDS = Object.keys(EVENT_KIND_SET) as MissionEventKind[];

/** The status is always in words; the tone only supports it (NACKED, TIMED_OUT and FAILED differ by their text). */
export const STATUS_TONE: Record<CommandStatus, Tone> = {
  PENDING: "neutral",
  SENT: "neutral",
  ACKED: "ok",
  NACKED: "crit",
  TIMED_OUT: "crit",
  FAILED: "crit",
};

export const DASH = "—";

/**
 * A `datetime-local` value (`2026-01-01T10:30`) as an ISO UTC time. The page shows every time in UTC, so
 * the field means UTC too. An empty or unreadable value is no filter (undefined).
 */
export function toUtcIso(local: string): string | undefined {
  if (!local) return undefined;
  const time = Date.parse(local.length === 16 ? `${local}:00Z` : `${local}Z`);
  return Number.isNaN(time) ? undefined : new Date(time).toISOString();
}

/** From is later than To: the server would answer 200 with nothing, which reads as an empty log. */
export const rangeIsBackwards = (since: string | undefined, until: string | undefined): boolean =>
  since !== undefined && until !== undefined && Date.parse(since) > Date.parse(until);

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const isUuid = (value: string): boolean => UUID.test(value);

/** `120 ms`, or a dash while there is no reply yet. */
export const durationText = (ms: number | null): string => (ms === null ? DASH : `${ms} ms`);

const valueText = (value: unknown): string => {
  if (Array.isArray(value)) return `${value.length} ${value.length === 1 ? "item" : "items"}`;
  if (typeof value === "object" && value !== null) return JSON.stringify(value);
  return String(value);
};

/** `key value` pairs of an event's data, in one line of plain text. Never HTML. */
export function dataText(data: Record<string, unknown>): string {
  const pairs = Object.entries(data).map(([key, value]) => `${key} ${valueText(value)}`);
  return pairs.length === 0 ? DASH : pairs.join(", ");
}

export const SUMMARY_LENGTH = 60;
/** The same text cut to a short length with an ellipsis. */
export function dataSummary(data: Record<string, unknown>, max = SUMMARY_LENGTH): string {
  // By code points, so an emoji at the cut is never split into a broken half.
  const chars = Array.from(dataText(data));
  return chars.length <= max ? chars.join("") : `${chars.slice(0, max - 1).join("")}…`;
}

/** More than one namespace among the entries: only then does a namespace column say anything. */
export const hasSeveralNamespaces = (entries: readonly { namespace: string }[]): boolean =>
  new Set(entries.map((entry) => entry.namespace)).size > 1;
