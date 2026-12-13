// "Go home" on an open battery alert (issue 119, decision 2): one action, one set of rules and one result
// display, shared by the Map alert tray and the Alerts page. It sends RETURN_HOME; it neither
// acknowledges nor removes the alert.
import { computed, type ComputedRef, type Ref } from "vue";
import type { Alert, Command } from "../api/types";
import { blockedReason } from "../commands/availability";
import { COMMAND_LABEL, commandOutcome, type Outcome } from "../commands/outcome";
import { useAlertsStore } from "../stores/alerts";
import { useAuthStore } from "../stores/auth";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useNow } from "./useNow";

// Mirror the ingestor defaults for UI guidance if a link or command update never arrives.
const FRESH_MS = 5_000;
const REPLY_MS = 10_000;
const PENDING_MS = 30_000;
const WARNING_EXPIRY_MS = 60_000;
const RETURNING_REASON = "Already returning home";

// A missing socket event must not leave the controls busy indefinitely. The actual result
// still comes from the command store, including late replies after this UI window.
function stillWaiting(command: Command, receivedAt: number, now: number): boolean {
  if (command.status === "PENDING") return now - receivedAt < PENDING_MS;
  if (command.status !== "SENT") return false;
  const sent = Date.parse(command.sent_at ?? "");
  const start = Number.isFinite(sent) ? Math.max(sent, receivedAt) : receivedAt;
  return now - start < REPLY_MS;
}

export interface AlertGoHome {
  /** The button is there: the role may command, the alert is open and about low or critical battery. */
  offers: (alert: Alert) => boolean;
  /** Why it cannot be pressed now, or null. */
  blocked: (alert: Alert) => string | null;
  /** A RETURN_HOME for this alert's drone is being sent. */
  going: (alert: Alert) => boolean;
  /** What came of pressing it, following the command (a later ACK, NACK or timeout shows too). */
  outcome: (alert: Alert) => Outcome | null;
  send: (alert: Alert) => Promise<void>;
}

/** `alerts`: the rows the page shows, so the outcomes are read for them only. */
export function useAlertGoHome(
  alerts: ComputedRef<readonly Alert[]>,
  now: Ref<number> = useNow(),
): AlertGoHome & { outcomes: ComputedRef<Map<string, Outcome | null>> } {
  const store = useAlertsStore();
  const auth = useAuthStore();
  const commands = useCommandsStore();
  const connection = useConnectionStore();
  const fleet = useFleetStore();

  const canCommand = computed(() => auth.can("command:send"));
  const offers = (alert: Alert): boolean =>
    canCommand.value && !alert.cleared_at && (alert.code === "LOW_BATTERY" || alert.code === "CRITICAL_BATTERY");

  function blocked({ drone_id: id }: Alert): string | null {
    const state = fleet.drones.get(id)?.state ?? null;
    const live = connection.status === "live";
    if (live && state?.link === "UP" && state.flight_state === "RETURNING") {
      const seen = Date.parse(state.last_seen_at ?? state.ts ?? "");
      if (Math.abs(now.value - seen) < FRESH_MS) return RETURNING_REASON;
    }
    return blockedReason("RETURN_HOME", state, live);
  }

  function going({ drone_id: id }: Alert): boolean {
    const request = store.homeRequests.get(id);
    if (!request) return false;
    if (!request.commandId) return now.value - request.receivedAt < PENDING_MS;
    const command = commands.forDrone(id).find((row) => row.id === request.commandId);
    return !!command && stillWaiting(command, request.receivedAt, now.value);
  }

  function outcome(alert: Alert): Outcome | null {
    const sent = store.homeReceipts.get(alert.id);
    if (!sent || !canCommand.value) return null;
    const returning = blocked(alert) === RETURNING_REASON;
    if ("error" in sent) return returning || now.value >= sent.expiresAt ? null : { text: sent.error, failed: true };
    const age = now.value - sent.receivedAt;
    if (!sent.commandId) {
      if (age < PENDING_MS || age >= WARNING_EXPIRY_MS || returning) return null;
      return { text: "Request unconfirmed. Check the drone before retrying.", failed: true };
    }
    const command = commands.forDrone(sent.droneId).find((row) => row.id === sent.commandId);
    if (!command) return null;
    if ((command.status === "PENDING" || command.status === "SENT") && !stillWaiting(command, sent.receivedAt, now.value)) {
      if (returning || age >= WARNING_EXPIRY_MS) return null;
      return { text: "Return home has no recent update. Check the drone before retrying.", failed: true };
    }
    return commandOutcome(command, COMMAND_LABEL.RETURN_HOME);
  }
  const outcomes = computed(() => new Map(alerts.value.map((alert) => [alert.id, outcome(alert)] as const)));

  async function send(alert: Alert): Promise<void> {
    if (!offers(alert) || going(alert) || blocked(alert)) return;
    await store.sendHome(alert);
  }

  return { offers, blocked, going, outcome, outcomes, send };
}
