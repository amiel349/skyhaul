import { defineStore } from "pinia";
import { shallowReactive } from "vue";
import { api } from "../api/client";
import type { ApiError, Command, CommandStatus, DirectCommandType, FlyTo, FlyToDispatch, components } from "../api/types";
import { latestAcceptedMovement } from "../commands/activeGoto";
import type { Payload } from "../commands/payload";
import { useCommandNoticesStore } from "./commandNotices";
import { useFlightOutcomesStore } from "./flightOutcomes";
import { namespaceOf, retiredNamespaces } from "./namespace";

type SendFailure = {
  ok: false;
  kind: "validation" | "rate_limited" | "not_sent" | "rejected" | "unreachable";
  message: string;
  fields?: Record<string, string[]>;
  retryAfterS?: number;
};

export type SendResult = { ok: true; command: Command } | SendFailure;
type FlyToResult = ({ ok: true } & FlyToDispatch) | SendFailure;

function sendFailure(response: Response, error: ApiError | undefined): SendFailure {
  const detail = error?.detail ?? "Could not send the command";
  switch (response.status) {
    case 403:
      return { ok: false, kind: "rejected", message: "Not allowed" };
    case 422:
      return { ok: false, kind: "validation", message: detail, fields: error?.fields };
    case 429: {
      const retry = Number(response.headers.get("Retry-After"));
      return {
        ok: false,
        kind: "rate_limited",
        message: "Too many commands, wait",
        retryAfterS: Number.isFinite(retry) && retry > 0 ? retry : undefined,
      };
    }
    case 503:
      return { ok: false, kind: "not_sent", message: detail };
    default:
      return { ok: false, kind: "rejected", message: detail };
  }
}

function partialFlyTo(response: Response): SendFailure {
  const ids = response.headers.get("X-Confirmed-Command-Ids");
  const confirmed = ids?.split(",").filter((id) => id.trim() !== "").length;
  const summary = confirmed === undefined ? "The broker did not confirm every command." : `The broker confirmed ${confirmed} of 3 commands.`;
  const uncertain = response.headers.get("X-Dispatch-Uncertain") !== "false";
  const delivery = uncertain
    ? "The unconfirmed commands may still reach the drone."
    : "Only the confirmed commands can reach the drone.";
  return {
    ok: false,
    kind: "not_sent",
    message: `${summary} ${delivery} Check the command log before sending again.`,
  };
}

/**
 * How far a command got. A later reply (ACKED/NACKED) outranks TIMED_OUT and FAILED; a status never goes
 * back to a lower rank, so a late or repeated event cannot undo a newer one.
 */
const RANK: Record<CommandStatus, number> = {
  PENDING: 0,
  SENT: 1,
  TIMED_OUT: 2,
  ACKED: 3,
  NACKED: 3,
  FAILED: 2,
};

function newestFirst(a: Command, b: Command): number {
  if (a.created_at !== b.created_at) return a.created_at < b.created_at ? 1 : -1;
  return a.id < b.id ? 1 : a.id > b.id ? -1 : 0;
}

export const useCommandsStore = defineStore("commands", () => {
  const byDrone = shallowReactive(new Map<string, Command[]>());
  const loadError = shallowReactive(new Map<string, string>());
  /** Bumped by reset(): an answer that was in flight at sign-out is dropped. */
  let epoch = 0;
  const retired = retiredNamespaces();
  /** The send attempt that has not been answered for good yet; a retry of it reuses the key. */
  let attempt: { fingerprint: string; key: string } | null = null;

  const forDrone = (droneId: string): Command[] => byDrone.get(droneId) ?? [];

  /**
   * Insert or merge by id. An older status, or a duplicate, changes nothing. `live` marks a socket
   * event: a failure seen live may pop up (#281), one read from history never does.
   */
  function applyUpdate(incoming: Command, live = false): void {
    if (retired.holds(incoming.drone_id)) return;
    const rows = forDrone(incoming.drone_id);
    const known = rows.find((row) => row.id === incoming.id);
    if (known) {
      if (RANK[incoming.status] < RANK[known.status]) return;
      if (known.status === incoming.status && known.late === incoming.late) return;
      useFlightOutcomesStore().commandSent(incoming);
      byDrone.set(
        incoming.drone_id,
        rows.map((row) => (row.id === incoming.id ? incoming : row)),
      );
    } else {
      useFlightOutcomesStore().commandSent(incoming);
      byDrone.set(incoming.drone_id, [...rows, incoming].sort(newestFirst));
    }
    if (known?.status !== incoming.status) useCommandNoticesStore().observe(incoming, known?.status, live);
  }

  /** A sandbox run is over or was replaced: its commands are gone. */
  function purgeNamespace(namespace: string): void {
    retired.retire(namespace);
    for (const rows of [byDrone, loadError]) {
      for (const id of [...rows.keys()]) if (namespaceOf(id) === namespace) rows.delete(id);
    }
  }

  type CommandPage = components["schemas"]["CommandPage"];
  const firstPages = new Map<string, Promise<CommandPage | null>>();

  async function readPage(droneId: string, cursor?: string): Promise<CommandPage | null> {
    const started = epoch;
    try {
      const { data, response } = await api.GET("/drones/{drone_id}/commands", {
        params: { path: { drone_id: droneId }, query: { cursor } },
      });
      if (started !== epoch || retired.holds(droneId)) return null;
      if (!data) {
        if (!cursor) loadError.set(droneId, response.status === 404 ? "Drone not found" : "Could not load the commands");
        return null;
      }
      if (!cursor) loadError.delete(droneId);
      for (const item of data.items) applyUpdate(item);
      return data;
    } catch {
      if (!cursor && started === epoch && !retired.holds(droneId)) loadError.set(droneId, "Could not load the commands");
      return null;
    }
  }

  function firstPage(droneId: string, refresh = false): Promise<CommandPage | null> {
    const already = firstPages.get(droneId);
    if (already && !refresh) return already;
    // A log can join a map refresh. The map must read after the target or connection changed.
    const request = readPage(droneId).finally(() => {
      if (firstPages.get(droneId) === request) firstPages.delete(droneId);
    });
    firstPages.set(droneId, request);
    return request;
  }

  async function load(droneId: string): Promise<void> {
    await firstPage(droneId);
  }

  async function loadMovement(droneId: string, isCurrent: () => boolean): Promise<void> {
    let page = await firstPage(droneId, true);
    // Stop on evidence from this read. A cached movement may be older than the next page.
    while (page?.next_cursor && isCurrent() && !latestAcceptedMovement(page.items)) {
      page = await readPage(droneId, page.next_cursor);
    }
  }

  async function send(droneId: string, type: DirectCommandType, payload: Payload): Promise<SendResult> {
    const started = epoch;
    const fingerprint = JSON.stringify([droneId, type, payload]);
    if (attempt?.fingerprint !== fingerprint) attempt = { fingerprint, key: crypto.randomUUID() };
    const key = attempt.key;
    try {
      const { data, error, response } = await api.POST("/drones/{drone_id}/commands", {
        params: { path: { drone_id: droneId }, header: { "Idempotency-Key": key } },
        // The generated type says Record<string, never>; the real shape is the per-type payload.
        body: { type, payload: payload as Record<string, never> },
      });
      if (data) {
        attempt = null;
        if (started === epoch) applyUpdate(data);
        return { ok: true, command: data };
      }
      const failure = sendFailure(response, error);
      if (response.status !== 429 && response.status !== 503) {
        attempt = null; // A definite rejection ends this attempt.
      }
      return failure;
    } catch {
      return { ok: false, kind: "unreachable", message: "Could not reach the server" };
    }
  }

  async function flyTo(droneId: string, target: FlyTo): Promise<FlyToResult> {
    const started = epoch;
    try {
      const { data, error, response } = await api.POST("/drones/{drone_id}/fly-to", {
        params: { path: { drone_id: droneId } },
        body: target,
      });
      if (data) {
        if (started === epoch) {
          for (const row of data.commands) applyUpdate(row);
        }
        return { ok: true, commands: data.commands };
      }
      if (response.status === 409 && error?.error === "drone_not_landed") {
        return { ok: false, kind: "rejected", message: "This action requires a landed drone. If it is airborne, use Send Go to." };
      }
      if (response.status === 503 && error?.error === "command_not_sent") {
        // The server records all three attempts. Read after the POST so even a log opened before it can show them.
        if (started === epoch && !retired.holds(droneId)) void firstPage(droneId, true);
        return partialFlyTo(response);
      }
      return sendFailure(response, error);
    } catch {
      return { ok: false, kind: "unreachable", message: "Could not reach the server. Check the command log before sending again." };
    }
  }

  function reset(): void {
    epoch += 1;
    retired.clear();
    byDrone.clear();
    loadError.clear();
    firstPages.clear();
    attempt = null;
  }

  return { byDrone, loadError, forDrone, applyUpdate, purgeNamespace, load, loadMovement, send, flyTo, reset };
});
