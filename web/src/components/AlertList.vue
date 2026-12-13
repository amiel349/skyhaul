<script setup lang="ts">
// The alert tray under the map: a 36 px bar that says how many alerts are open, and opens to the rows that
// need someone. It reads every open alert (store `open`), whatever the Alerts page filters say.
import { computed, nextTick, onMounted, ref, shallowRef, watch } from "vue";
import type { Alert, AlertSeverity } from "../api/types";
import { useAlertsStore } from "../stores/alerts";
import { useAuthStore } from "../stores/auth";
import { useFleetStore } from "../stores/fleet";
import { useSelectionStore } from "../stores/selection";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import AppTooltip from "./AppTooltip.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import { alertDetail, alertTitle } from "./alertView";
import RelTime from "./RelTime.vue";
import RowMenu from "./RowMenu.vue";
import StatusChip from "./StatusChip.vue";
import type { Tone } from "./status";
import { useAlertGoHome } from "./useAlertGoHome";

const emit = defineEmits<{ expanded: [open: boolean]; headerHeight: [pixels: number] }>();

const alerts = useAlertsStore();
const auth = useAuthStore();
const fleet = useFleetStore();
const selection = useSelectionStore();

// The tray owns the first load (the page always renders it); a socket reconnect refetches in the fleet store.
onMounted(() => void alerts.refetch());

const TONE: Record<AlertSeverity, Tone> = { CRITICAL: "crit", WARNING: "warn", INFO: "neutral" };

// Without the permission a control is not there at all. The server checks it on every call.
const canAck = computed(() => auth.can("alert:ack"));
const canRemove = computed(() => auth.can("alert:remove"));

// "Go home" on an open battery alert: the same action and rules as on the Alerts page.
const home = useAlertGoHome(computed(() => alerts.open));
const homeOutcomes = home.outcomes;

const droneName = (id: string): string => fleet.drones.get(id)?.name ?? id;

const needsAck = (alert: Alert): boolean => !alert.cleared_at && !alert.acknowledged_at;
const ackedBy = (alert: Alert): string =>
  alert.acknowledged_by && alert.acknowledged_by === auth.user?.id ? "you" : "another user";

// ---- The fold. Open by itself for an unacknowledged CRITICAL alert, a new one or one already there when the page
// first reads the alerts (a critical alert nobody has seen must not hide behind a fold). Warnings and info
// alerts never open it: the bar's count shows them. The dispatcher's own choice wins, except over a new critical. ----
const count = computed(() => alerts.open.length);
const loading = computed(() => !alerts.openLoaded && !alerts.openFailed);
const failed = computed(() => alerts.openFailed);
const canFold = computed(() => alerts.openLoaded && count.value > 0);
const hasUnackedCritical = computed(() => alerts.open.some((alert) => alert.severity === "CRITICAL" && needsAck(alert)));
/** A critical alert waited for someone: the tray stays open after it is acknowledged (it only dims), until the dispatcher folds it. */
const wasWaiting = ref(false);
watch(hasUnackedCritical, (waiting) => waiting && (wasWaiting.value = true), { immediate: true });
/** The dispatcher's own fold or unfold; null until they touch it. A new critical alert overrides it. */
const choice = ref<boolean | null>(null);
const expanded = computed(() => canFold.value && (choice.value ?? wasWaiting.value));
watch(expanded, (open) => emit("expanded", open), { immediate: true });
defineExpose({ showRows: () => { if (canFold.value) choice.value = true; } });
watch(count, (n) => {
  if (n === 0) {
    choice.value = null;
    wasWaiting.value = false;
  }
});
const toggleButton = ref<HTMLButtonElement | null>(null);
const bar = ref<HTMLElement | null>(null);
watch(bar, (element, _, onCleanup) => {
  if (!element) return;
  const observer = new ResizeObserver(() => {
    const borders = root.value ? root.value.offsetHeight - root.value.clientHeight : 0;
    emit("headerHeight", element.offsetHeight + borders);
  });
  observer.observe(element);
  onCleanup(() => observer.disconnect());
}, { flush: "post" });
function toggle(): void {
  choice.value = !expanded.value;
}

const summary = computed(() => {
  if (loading.value) return "Loading alerts…";
  if (!alerts.openLoaded) return "Alerts";
  if (count.value === 0) return "No open alerts";
  const open = `${count.value}${alerts.openMore ? "+" : ""} open`;
  return alerts.openCritical > 0 ? `${open} · ${alerts.openCritical} critical` : open;
});

// Store order breaks ties by acknowledgement and recency. Severity takes precedence here.
const priority = computed(() =>
  alerts.open.find((alert) => alert.severity === "CRITICAL")
  ?? alerts.open.find((alert) => alert.severity === "WARNING"),
);

// A critical alert that arrives unacknowledged opens the tray and is announced, politely and with no focus
// move. What was there when the tray first read the alerts is not new.
const announcement = ref("");
const seen = new Set<string>();
let primed = false;
watch(
  () => [alerts.openLoaded, alerts.open] as const,
  ([loaded, open]) => {
    if (!loaded) return;
    const fresh = open.filter((alert) => !seen.has(alert.id));
    for (const alert of fresh) seen.add(alert.id);
    if (primed) {
      const critical = fresh.find((alert) => alert.severity === "CRITICAL" && needsAck(alert));
      if (critical) {
        choice.value = true;
        announcement.value = `New critical alert: ${alertTitle(critical.code)} on ${droneName(critical.drone_id)}`;
      }
    }
    primed = true;
  },
  { immediate: true },
);

const root = ref<HTMLElement | null>(null);
/** A removal takes the focused button with it: park the focus on the tray, not on the page. */
async function keepFocus(): Promise<void> {
  await nextTick();
  if (document.activeElement === null || document.activeElement === document.body) {
    (toggleButton.value ?? root.value)?.focus();
  }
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
    ref="root"
    class="tray"
    aria-label="Alerts"
    tabindex="-1"
    data-testid="alerts"
  >
    <div
      ref="bar"
      class="bar"
    >
      <button
        v-if="canFold"
        ref="toggleButton"
        type="button"
        class="toggle"
        :aria-expanded="expanded"
        aria-controls="alert-tray-rows"
        data-testid="alerts-toggle"
        @click="toggle"
      >
        <AppIcon
          name="chevron"
          class="chev"
          :class="{ open: expanded }"
        />
        <span
          class="summary"
          :class="{ crit: alerts.openCritical > 0 }"
          data-testid="alerts-summary"
        >{{ summary }}</span>
        <span
          v-if="!expanded && priority"
          class="priority"
          :class="{ crit: priority.severity === 'CRITICAL' }"
        >· {{ alertTitle(priority.code) }} on {{ droneName(priority.drone_id) }}</span>
      </button>
      <span
        v-else
        class="toggle plain"
        role="status"
        data-testid="alerts-summary"
      >{{ summary }}</span>
      <span
        v-if="failed"
        class="failed"
        role="alert"
        data-testid="alerts-error"
      >{{ alerts.stale ? "The alerts may be out of date" : "Could not load the alerts" }}</span>
      <AppButton
        v-if="failed"
        size="sm"
        data-testid="alerts-retry"
        @click="void alerts.refetch()"
      >
        Retry
      </AppButton>
    </div>
    <div
      v-if="expanded"
      id="alert-tray-rows"
      class="body"
    >
      <ul
        class="list"
        aria-label="Alerts"
        data-testid="alert-list"
      >
        <li
          v-for="alert in alerts.open"
          :key="alert.id"
          class="item"
          :class="{ acked: !needsAck(alert) }"
          :data-testid="`alert-row-${alert.id}`"
        >
          <div class="line">
            <StatusChip
              :state="alert.severity"
              :tone="TONE[alert.severity]"
              :testid="`alert-severity-${alert.id}`"
            />
            <AppTooltip :text="alert.code">
              <template #default="{ id }">
                <strong
                  class="code"
                  tabindex="0"
                  :aria-describedby="id"
                  :data-testid="`alert-code-${alert.id}`"
                >{{ alertTitle(alert.code) }}</strong>
              </template>
            </AppTooltip>
            <button
              type="button"
              class="drone"
              :aria-label="`Open drone ${droneName(alert.drone_id)}`"
              :data-testid="`alert-drone-${alert.id}`"
              @click="void selection.open(alert.drone_id)"
            >
              {{ droneName(alert.drone_id) }}
            </button>
            <RelTime
              class="muted"
              :iso="alert.raised_at"
              :testid="`alert-raised-${alert.id}`"
            />
            <span class="actions">
              <AppButton
                v-if="home.offers(alert)"
                variant="primary"
                size="sm"
                :loading="home.going(alert)"
                :disabled="home.blocked(alert) !== null"
                :reason="home.blocked(alert) ?? undefined"
                :aria-label="`Go home: ${droneName(alert.drone_id)}, ${alertTitle(alert.code)}`"
                :data-testid="`alert-go-home-${alert.id}`"
                @click="void home.send(alert)"
              >
                Go home
              </AppButton>
              <AppButton
                v-if="canAck && needsAck(alert)"
                size="sm"
                :loading="alerts.acking.has(alert.id)"
                :aria-label="`Acknowledge ${alertTitle(alert.code)} on ${droneName(alert.drone_id)}`"
                :data-testid="`alert-ack-${alert.id}`"
                @click="void alerts.ack(alert.id)"
              >
                Acknowledge
              </AppButton>
              <RowMenu
                v-if="canRemove"
                :label="`More actions for ${alertTitle(alert.code)} on ${droneName(alert.drone_id)}`"
                :items="[{ key: 'remove', label: 'Remove', tone: 'danger' }]"
                :testid="`alert-menu-${alert.id}`"
                @select="askToRemove(alert)"
              />
            </span>
          </div>
          <!-- Drone text is untrusted: always interpolated, never HTML. -->
          <div
            v-if="alertDetail(alert)"
            class="message"
            :data-testid="`alert-message-${alert.id}`"
          >
            {{ alertDetail(alert) }}
          </div>
          <div
            v-if="alert.acknowledged_at"
            class="muted"
            :data-testid="`alert-acked-${alert.id}`"
          >
            Acknowledged by {{ ackedBy(alert) }} <RelTime :iso="alert.acknowledged_at" />
          </div>
          <div
            v-if="home.offers(alert) && home.blocked(alert)"
            class="muted"
            :data-testid="`alert-go-home-reason-${alert.id}`"
          >
            Go home is unavailable: {{ home.blocked(alert) }}.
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
    </div>
    <!-- Always there, so a screen reader hears the text that appears in it. -->
    <p
      class="sr"
      role="status"
      aria-live="polite"
      data-testid="alerts-announcement"
    >
      {{ announcement }}
    </p>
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
        <strong>{{ alertTitle(confirming.code) }}</strong> on <strong>{{ droneName(confirming.drone_id) }}</strong> has not been
        acknowledged yet. It is removed for everyone and cannot be undone.
      </p>
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.tray {
  position: relative;
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
.tray:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
/* The summary stays visible at every tray size. */
.bar {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
  min-height: 36px;
  padding: 0 var(--space-3) 0 var(--space-1);
}
.toggle {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  text-align: start;
  overflow-wrap: anywhere;
  min-width: 0;
  gap: 0 var(--space-1);
  min-height: 28px;
  padding: 0 var(--space-2);
  font: inherit;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink);
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
}
button.toggle {
  cursor: pointer;
}
button.toggle:hover {
  background: var(--hover);
}
button.toggle:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.toggle.plain {
  color: var(--muted);
  font-weight: 400;
}
.chev {
  transform: rotate(-90deg);
  transition: transform 0.12s;
}
.chev.open {
  transform: none;
}
.priority {
  color: var(--warn);
}
.summary.crit,
.priority.crit {
  color: var(--crit);
}
.failed {
  font-size: var(--text-sm);
  color: var(--crit);
}
.body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  border-top: 1px solid var(--line);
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
  padding: var(--space-1) var(--space-3);
  display: flex;
  flex-direction: column;
}
.item {
  padding: var(--space-2) 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-1);
  font-size: var(--text-sm);
  overflow-wrap: anywhere;
  border-bottom: 1px solid var(--line);
}
.item:last-child {
  border-bottom: 0;
}
.item.acked .message {
  color: var(--muted);
}
.line {
  align-self: stretch;
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}
.code {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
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
.drone:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  /* A narrow row may have no room for the buttons side by side. */
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: var(--space-2);
}
.muted {
  color: var(--muted);
  font-size: var(--text-xs);
}
.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: 0;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
@media (prefers-reduced-motion: reduce) {
  .chev {
    transition: none;
  }
}
</style>
