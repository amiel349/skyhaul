// "Go home" on an open battery alert (issue 119, decision 2): one action, one set of rules and one result
// display, shared by the Map alert tray and the Alerts page. It sends RETURN_HOME; it neither
// acknowledges nor removes the alert.
import { computed, shallowReactive, type ComputedRef } from "vue";
import type { Alert, Command } from "../api/types";
import { blockedReason } from "../commands/availability";
import { COMMAND_LABEL, commandOutcome, type Outcome } from "../commands/outcome";
import { useAuthStore } from "../stores/auth";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";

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
export function useAlertGoHome(alerts: ComputedRef<readonly Alert[]>): AlertGoHome & { outcomes: ComputedRef<Map<string, Outcome | null>> } {
  const auth = useAuthStore();
  const commands = useCommandsStore();
  const connection = useConnectionStore();
  const fleet = useFleetStore();

  const canCommand = computed(() => auth.can("command:send"));
  const offers = (alert: Alert): boolean =>
    canCommand.value && !alert.cleared_at && (alert.code === "LOW_BATTERY" || alert.code === "CRITICAL_BATTERY");
  const blocked = (alert: Alert): string | null =>
    blockedReason("RETURN_HOME", fleet.drones.get(alert.drone_id)?.state ?? null, connection.status === "live");

  /** By drone, not by alert: one drone can have both battery alerts, and one command is enough. */
  const goingHome = shallowReactive(new Set<string>());
  const homeSent = shallowReactive(new Map<string, { command: Command } | { error: string }>());

  function outcome(alert: Alert): Outcome | null {
    const sent = homeSent.get(alert.id);
    if (!sent) return null;
    if ("error" in sent) return { text: sent.error, failed: true };
    return commandOutcome(
      commands.forDrone(alert.drone_id).find((row) => row.id === sent.command.id) ?? sent.command,
      COMMAND_LABEL.RETURN_HOME,
    );
  }
  const outcomes = computed(() => new Map(alerts.value.map((alert) => [alert.id, outcome(alert)] as const)));

  async function send(alert: Alert): Promise<void> {
    if (goingHome.has(alert.drone_id) || blocked(alert)) return;
    goingHome.add(alert.drone_id);
    homeSent.delete(alert.id);
    const result = await commands.send(alert.drone_id, "RETURN_HOME", {});
    goingHome.delete(alert.drone_id);
    if (result.ok) {
      homeSent.set(alert.id, { command: result.command });
      return;
    }
    const wait = result.retryAfterS ? ` ${result.retryAfterS} s` : "";
    homeSent.set(alert.id, { error: `Return home failed: ${result.message}${wait}` });
  }

  return { offers, blocked, going: (alert) => goingHome.has(alert.drone_id), outcome, outcomes, send };
}
