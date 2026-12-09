<script setup lang="ts">
import { computed, nextTick, onMounted, ref, shallowReactive, shallowRef } from "vue";
import type { Alert, AlertSeverity, Command } from "../api/types";
import { blockedReason } from "../commands/availability";
import { useAlertsStore, type SeverityFilter } from "../stores/alerts";
import { useAuthStore } from "../stores/auth";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useSelectionStore } from "../stores/selection";
import { formatTimestamp } from "./format";
import AlertBadge from "./AlertBadge.vue";
import AppButton from "./AppButton.vue";
import AppSelect from "./AppSelect.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import RemoveFilteredAlerts from "./RemoveFilteredAlerts.vue";
import StatusChip from "./StatusChip.vue";
import type { Tone } from "./status";

const alerts = useAlertsStore();
const auth = useAuthStore();
const commands = useCommandsStore();
const connection = useConnectionStore();
const fleet = useFleetStore();
const selection = useSelectionStore();

// The list owns the first load (the page always renders it); a socket reconnect refetches in the fleet store.
onMounted(() => void alerts.refetch());

const SEVERITIES: SeverityFilter[] = ["ALL", "CRITICAL", "WARNING", "INFO"];
const TONE: Record<AlertSeverity, Tone> = { CRITICAL: "crit", WARNING: "warn", INFO: "neutral" };

// Without the permission a control is not there at all. The server checks it on every call.
const canAck = computed(() => auth.can("alert:ack"));
const canRemove = computed(() => auth.can("alert:remove"));
const canCommand = computed(() => auth.can("command:send"));

// "Go home" on an open battery alert sends RETURN_HOME (issue 119). It neither acknowledges nor
// removes the alert.
const offersGoHome = (alert: Alert): boolean =>
  canCommand.value && !alert.cleared_at && (alert.code === "LOW_BATTERY" || alert.code === "CRITICAL_BATTERY");
const goHomeBlocked = (alert: Alert): string | null =>
  blockedReason("RETURN_HOME", fleet.drones.get(alert.drone_id)?.state ?? null, connection.status === "live");

/** By drone, not by alert: one drone can have both battery alerts, and one command is enough. */
const goingHome = shallowReactive(new Set<string>());
/** What came of pressing it on an alert: the command the server took, or why there is none. */
const homeSent = shallowReactive(new Map<string, { command: Command } | { error: string }>());

interface Outcome {
  text: string;
  failed: boolean;
}

function commandOutcome(command: Command): Outcome {
  switch (command.status) {
    case "PENDING":
    case "SENT":
      return { text: "Return home sent. Waiting for the drone.", failed: false };
    case "ACKED":
      return { text: "The drone accepted Return home.", failed: false };
    case "NACKED": {
      const why = [command.nack_reason, command.nack_detail].filter(Boolean).join(": ");
      return { text: `The drone refused Return home. ${why}`.trim(), failed: true };
    }
    case "TIMED_OUT":
      return { text: "No reply from the drone to Return home.", failed: true };
    case "FAILED":
      return { text: "Return home was not sent to the drone.", failed: true };
  }
}

/** Follows the command, so a later ACK, NACK or timeout shows on the alert too. */
function homeOutcome(alert: Alert): Outcome | null {
  const sent = homeSent.get(alert.id);
  if (!sent) return null;
  if ("error" in sent) return { text: sent.error, failed: true };
  return commandOutcome(commands.forDrone(alert.drone_id).find((row) => row.id === sent.command.id) ?? sent.command);
}

/** The alerts in the table with what to show about Go home on each. */
const homeOutcomes = computed(
  () => new Map(alerts.visible.map((alert) => [alert.id, homeOutcome(alert)] as const)),
);

async function goHome(alert: Alert): Promise<void> {
  if (goingHome.has(alert.drone_id) || goHomeBlocked(alert)) return;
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

const droneName = (id: string): string => fleet.drones.get(id)?.name ?? id;
// Every drone that is known or has an alert, so an alert for an unknown drone can still be filtered.
const droneOptions = computed(() => {
  const ids = new Set<string>(fleet.drones.keys());
  for (const alert of alerts.byId.values()) ids.add(alert.drone_id);
  // The chosen drone stays an option after its last alert is removed.
  if (alerts.filter.droneId) ids.add(alerts.filter.droneId);
  return [...ids].sort().map((id) => ({ id, name: droneName(id) }));
});

const severityOptions = SEVERITIES.map((value) => ({ value, label: value === "ALL" ? "All severities" : value }));
const OPEN_OPTIONS = [
  { value: "open", label: "Open only" },
  { value: "all", label: "All alerts" },
];
const droneSelectOptions = computed(() => [
  { value: "", label: "All drones" },
  ...droneOptions.value.map((drone) => ({ value: drone.id, label: drone.name })),
]);

const needsAck = (alert: Alert): boolean => !alert.cleared_at && !alert.acknowledged_at;
const ackedBy = (alert: Alert): string =>
  alert.acknowledged_by && alert.acknowledged_by === auth.user?.id ? "you" : (alert.acknowledged_by ?? "unknown");

const heading = ref<HTMLHeadingElement | null>(null);
/** A removal takes the focused button with it: park the focus on the title, not on the page. */
async function keepFocus(): Promise<void> {
  await nextTick();
  if (document.activeElement === null || document.activeElement === document.body) heading.value?.focus();
}

/** The unacknowledged alert the dialog asks about, as it was when Remove was pressed. */
const confirming = shallowRef<Alert | null>(null);

async function removeAlert(id: string): Promise<void> {
  const result = await alerts.remove(id);
  if (confirming.value?.id === id) confirming.value = null;
  if (result.ok) await keepFocus();
}

function askToRemove(alert: Alert): void {
  if (alert.acknowledged_at) void removeAlert(alert.id);
  else confirming.value = alert;
}

function confirmRemoval(): void {
  if (confirming.value) void removeAlert(confirming.value.id);
}
</script>

<template>
  <section
    class="alerts"
    aria-labelledby="alerts-heading"
    data-testid="alerts"
  >
    <div class="head">
      <h2
        id="alerts-heading"
        ref="heading"
        tabindex="-1"
      >
        Alerts
      </h2>
      <AlertBadge
        class="count"
        :show-label="false"
      />
      <AppSelect
        id="alerts-severity"
        label="Severity"
        :model-value="alerts.filter.severity"
        :options="severityOptions"
        data-testid="alerts-filter-severity"
        @update:model-value="alerts.setFilter({ severity: $event as SeverityFilter })"
      />
      <AppSelect
        id="alerts-drone"
        label="Drone"
        :model-value="alerts.filter.droneId"
        :options="droneSelectOptions"
        data-testid="alerts-filter-drone"
        @update:model-value="alerts.setFilter({ droneId: $event })"
      />
      <AppSelect
        id="alerts-open"
        label="Show"
        :model-value="alerts.filter.openOnly ? 'open' : 'all'"
        :options="OPEN_OPTIONS"
        data-testid="alerts-filter-open"
        @update:model-value="alerts.setFilter({ openOnly: $event === 'open' })"
      />
      <RemoveFilteredAlerts
        v-if="canRemove"
        @removed="void keepFocus()"
      />
    </div>
    <p
      v-if="alerts.loadError.failed"
      class="note err"
      role="alert"
      data-testid="alerts-error"
    >
      Could not load the alerts
    </p>
    <p
      v-if="alerts.visible.length === 0 && !alerts.loadError.failed"
      class="note"
      data-testid="alerts-empty"
    >
      No alerts
    </p>
    <ul
      v-if="alerts.visible.length > 0"
      class="list"
      aria-label="Alerts"
      data-testid="alert-list"
    >
      <li
        v-for="alert in alerts.visible"
        :key="alert.id"
        class="item"
        :data-testid="`alert-row-${alert.id}`"
      >
        <div class="line">
          <StatusChip
            :state="alert.severity"
            :tone="TONE[alert.severity]"
            :testid="`alert-severity-${alert.id}`"
          />
          <strong
            class="mono"
            :data-testid="`alert-code-${alert.id}`"
          >{{ alert.code }}</strong>
          <button
            type="button"
            class="drone"
            :aria-label="`Open drone ${droneName(alert.drone_id)}`"
            :data-testid="`alert-drone-${alert.id}`"
            @click="void selection.open(alert.drone_id)"
          >
            {{ droneName(alert.drone_id) }}
          </button>
          <span
            class="mono muted"
            :data-testid="`alert-raised-${alert.id}`"
          >{{ formatTimestamp(alert.raised_at) }}</span>
          <span class="actions">
            <AppButton
              v-if="offersGoHome(alert)"
              variant="primary"
              size="sm"
              :loading="goingHome.has(alert.drone_id)"
              :disabled="goHomeBlocked(alert) !== null"
              :aria-label="`Go home: ${droneName(alert.drone_id)}, ${alert.code}`"
              :aria-describedby="goHomeBlocked(alert) ? `alert-go-home-reason-${alert.id}` : undefined"
              :data-testid="`alert-go-home-${alert.id}`"
              @click="void goHome(alert)"
            >
              Go home
            </AppButton>
            <AppButton
              v-if="canAck && needsAck(alert)"
              variant="secondary"
              size="sm"
              :loading="alerts.acking.has(alert.id)"
              :aria-label="`Acknowledge ${alert.code} on ${droneName(alert.drone_id)}`"
              :data-testid="`alert-ack-${alert.id}`"
              @click="void alerts.ack(alert.id)"
            >
              Acknowledge
            </AppButton>
            <AppButton
              v-if="canRemove"
              variant="danger"
              size="sm"
              :loading="alerts.removing.has(alert.id)"
              :aria-label="`Remove ${alert.code} on ${droneName(alert.drone_id)}`"
              :data-testid="`alert-remove-${alert.id}`"
              @click="askToRemove(alert)"
            >
              Remove
            </AppButton>
          </span>
        </div>
        <!-- Drone text is untrusted: always interpolated, never HTML. -->
        <div :data-testid="`alert-message-${alert.id}`">
          {{ alert.message }}
        </div>
        <div
          v-if="alert.acknowledged_at"
          class="muted"
          :data-testid="`alert-acked-${alert.id}`"
        >
          Acknowledged by {{ ackedBy(alert) }} at {{ formatTimestamp(alert.acknowledged_at) }}
        </div>
        <div
          v-if="alert.cleared_at"
          class="muted"
          :data-testid="`alert-cleared-${alert.id}`"
        >
          Cleared at {{ formatTimestamp(alert.cleared_at) }}
        </div>
        <div
          v-if="offersGoHome(alert) && goHomeBlocked(alert)"
          :id="`alert-go-home-reason-${alert.id}`"
          class="muted"
          :data-testid="`alert-go-home-reason-${alert.id}`"
        >
          Go home is unavailable: {{ goHomeBlocked(alert) }}.
        </div>
        <!-- A NACK carries drone text: interpolated like the message. -->
        <p
          v-if="homeOutcomes.get(alert.id)"
          :class="homeOutcomes.get(alert.id)?.failed ? 'err' : 'sent'"
          :role="homeOutcomes.get(alert.id)?.failed ? 'alert' : 'status'"
          :data-testid="`alert-go-home-result-${alert.id}`"
        >
          {{ homeOutcomes.get(alert.id)?.text }}
        </p>
        <p
          v-if="alerts.ackError.get(alert.id)"
          class="err"
          role="alert"
          :data-testid="`alert-ack-error-${alert.id}`"
        >
          {{ alerts.ackError.get(alert.id) }}
        </p>
        <p
          v-if="alerts.removeError.get(alert.id)"
          class="err"
          role="alert"
          :data-testid="`alert-remove-error-${alert.id}`"
        >
          {{ alerts.removeError.get(alert.id) }}
        </p>
      </li>
    </ul>
    <ConfirmDialog
      :open="confirming !== null"
      title="Remove this alert?"
      confirm-label="Remove"
      :busy="confirming !== null && alerts.removing.has(confirming.id)"
      testid="alert-remove-dialog"
      @confirm="confirmRemoval"
      @cancel="confirming = null"
    >
      <p v-if="confirming">
        {{ confirming.code }} on {{ droneName(confirming.drone_id) }} has not been acknowledged yet. It is removed for
        everyone and cannot be undone.
      </p>
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.alerts {
  flex: 1;
  min-height: 120px;
  overflow-y: auto;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
.head {
  display: flex;
  /* The filters have a label above them: controls line up at the bottom, not at the middle. */
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 12px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--line);
}
/* As tall as a select, so the title and its count sit level with the controls. */
.head h2,
.head > .count {
  display: inline-flex;
  align-items: center;
  height: 32px;
}
.head h2 {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
}
.head > .count {
  margin-right: auto;
  /* The number is in another font: its words share a baseline, and that line sits in the middle. */
  flex-wrap: wrap;
  align-content: center;
  align-items: baseline;
  box-sizing: border-box;
  padding-top: 2px; /* 1 px down: puts that line on the title's */
}
.head > .field {
  width: 150px;
}
.note {
  margin: 0;
  padding: 14px;
  color: var(--muted);
}
.err {
  color: var(--crit);
  margin: 0;
}
.sent {
  margin: 0;
}
.list {
  list-style: none;
  margin: 0;
  padding: 8px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.item {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  overflow-wrap: anywhere;
}
.line {
  align-self: stretch;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.drone {
  background: none;
  border: none;
  padding: 0;
  color: var(--accent);
  text-decoration: underline;
  cursor: pointer;
  font: inherit;
}
.actions {
  margin-left: auto;
  display: flex;
  /* A narrow row may have no room for three buttons side by side. */
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}
.mono {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
}
.muted {
  color: var(--muted);
}
</style>
