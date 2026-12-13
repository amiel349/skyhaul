<script setup lang="ts">
// The Alerts page: every alert in a table, from the same store as the alert panel on the map page.
// Controls are hidden by role only; the server decides on every call.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from "vue";
import type { Alert, AlertSeverity } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppSelect from "../components/AppSelect.vue";
import AppTooltip from "../components/AppTooltip.vue";
import { runBulk, type Step } from "../components/bulkRun";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import DataTable from "../components/DataTable.vue";
import type { Column } from "../components/dataTable";
import { alertDetail, alertTitle } from "../components/alertView";
import RelTime from "../components/RelTime.vue";
import RemoveFilteredAlerts from "../components/RemoveFilteredAlerts.vue";
import RowMenu from "../components/RowMenu.vue";
import SegmentedControl from "../components/SegmentedControl.vue";
import StatusChip from "../components/StatusChip.vue";
import type { Tone } from "../components/status";
import { useAlertGoHome } from "../components/useAlertGoHome";
import { useAlertsStore, type SeverityFilter } from "../stores/alerts";
import { useAuthStore } from "../stores/auth";
import { useFleetStore } from "../stores/fleet";
import { useSandboxStore } from "../stores/sandbox";

const alerts = useAlertsStore();
const auth = useAuthStore();
const fleet = useFleetStore();
const sandbox = useSandboxStore();

const canAck = computed(() => auth.can("alert:ack"));
const canRemove = computed(() => auth.can("alert:remove"));
const canCommand = computed(() => auth.can("command:send"));

// Same lifecycle as the map page: the drones for the names, and the socket for live alert events.
const loading = ref(alerts.byId.size === 0);
onMounted(async () => {
  void fleet.loadAll();
  fleet.startRealtime();
  if (auth.can("sandbox:use")) void sandbox.init();
  await alerts.refetch();
  loading.value = false;
});
onBeforeUnmount(() => {
  if (!auth.token) return;
  sandbox.leave();
  fleet.stopRealtime();
});

const TONE: Record<AlertSeverity, Tone> = { CRITICAL: "crit", WARNING: "warn", INFO: "neutral" };
const SEVERITY_RANK: Record<AlertSeverity, number> = { CRITICAL: 0, WARNING: 1, INFO: 2 };
const droneName = (id: string): string => fleet.drones.get(id)?.name ?? id;
const needsAck = (alert: Alert): boolean => !alert.cleared_at && !alert.acknowledged_at;
const acked = (alert: Alert): boolean => alert.acknowledged_at !== null;
const ackedByYou = (alert: Alert): boolean => !!alert.acknowledged_by && alert.acknowledged_by === auth.user?.id;
/** Open, acknowledged, cleared: the order the rows keep, whatever the sort (client side; the server only filters). */
const group = (alert: Alert): number => (alert.cleared_at ? 2 : acked(alert) ? 1 : 0);
const statusText = (alert: Alert): string =>
  alert.cleared_at ? "Cleared" : acked(alert) ? `Acknowledged by ${ackedByYou(alert) ? "you" : "another user"}` : "Open";

// Go home on open battery alerts: the same composable as the map's alert tray.
const home = useAlertGoHome(computed(() => alerts.visible));

const columns = computed<Column<Alert>[]>(() => [
  { key: "severity", header: "Severity", sortable: true, cell: (a) => a.severity, sortValue: (a) => SEVERITY_RANK[a.severity] },
  { key: "alert", header: "Alert", sortable: true, cell: (a) => `${alertTitle(a.code)} ${alertDetail(a)}`, sortValue: (a) => alertTitle(a.code) },
  { key: "drone", header: "Drone", sortable: true, cell: (a) => droneName(a.drone_id) },
  { key: "raised", header: "Raised", sortable: true, cell: (a) => a.raised_at, sortValue: (a) => a.raised_at },
  { key: "status", header: "Status", sortable: true, cell: statusText, sortValue: group },
  ...(canAck.value || canRemove.value || canCommand.value ? [{ key: "actions", header: "Actions" }] : []),
]);

// Filters. Severity, drone and open/all are the store's (the same ones as the map panel, and what the
// server is asked for); the text search is this page's own and works on the rows we hold.
const search = ref("");
const SEVERITIES: SeverityFilter[] = ["ALL", "CRITICAL", "WARNING", "INFO"];
const severityOptions = SEVERITIES.map((value) => ({ value, label: value === "ALL" ? "All severities" : value }));
const openOptions = [
  { value: "open", label: "Open", testid: "alerts-page-filter-open" },
  { value: "all", label: "All", testid: "alerts-page-filter-all" },
] as const;
const droneOptions = computed(() => {
  const ids = new Set<string>(fleet.drones.keys());
  for (const alert of alerts.byId.values()) ids.add(alert.drone_id);
  if (alerts.filter.droneId) ids.add(alerts.filter.droneId);
  return [
    { value: "", label: "All drones" },
    ...[...ids].sort().map((id) => ({ value: id, label: droneName(id) })),
  ];
});

const rows = computed(() => {
  const text = search.value.trim().toLowerCase();
  if (!text) return alerts.visible;
  // The cell shows the humanised code ("Low battery"), so that spelling is searchable too; the raw code still matches.
  return alerts.visible.filter((a) =>
    `${alertTitle(a.code)} ${a.code} ${a.message} ${alertDetail(a)}`.toLowerCase().includes(text),
  );
});

const plural = (count: number): string => (count === 1 ? "alert" : "alerts");
const rowLabel = (alert: Alert): string => `Select ${alertTitle(alert.code)} on ${droneName(alert.drone_id)}`;

// One alert: Remove asks first. Acknowledge is below, once the title ref exists to take the focus.
const confirming = shallowRef<Alert | null>(null);
async function removeOne(): Promise<void> {
  const alert = confirming.value;
  if (!alert) return;
  await alerts.remove(alert.id);
  confirming.value = null;
}

// Several: the same single-alert calls, one after the other, so the server's checks and the store's
// tombstones apply to each. The rows we have are the selection; the server may still say no to any.
const confirmingBulk = shallowRef<string[] | null>(null);
const working = ref(false);
const outcome = ref<{ text: string; failed: boolean } | null>(null);

const byKey = (keys: readonly string[]): Alert[] =>
  keys.map((key) => alerts.byId.get(key)).filter((a): a is Alert => a !== undefined);

/** One call per id through the shared runner; the rows that went through are deselected, the rest stay selected. */
async function runSelected(
  past: string,
  verb: string,
  ids: string[],
  step: (id: string) => Promise<Step>,
  clear: (keys?: string[]) => void,
): Promise<void> {
  working.value = true;
  outcome.value = null;
  const result = await runBulk(past, verb, "alert", ids, step);
  working.value = false;
  clear(result.done);
  outcome.value = { text: result.text, failed: result.failed };
}

function ackSelected(keys: string[], clear: (keys?: string[]) => void): Promise<void> {
  const ids = byKey(keys).filter(needsAck).map((a) => a.id);
  return runSelected("Acknowledged", "acknowledge", ids, (id) => alerts.ack(id), clear);
}

let clearAfterRemove: (keys?: string[]) => void = () => undefined;
function askToRemoveSelected(keys: string[], clear: (keys?: string[]) => void): void {
  confirmingBulk.value = byKey(keys).map((a) => a.id);
  clearAfterRemove = clear;
}

async function removeSelected(): Promise<void> {
  const ids = confirmingBulk.value;
  if (!ids) return;
  await runSelected("Removed", "remove", ids, (id) => alerts.remove(id), clearAfterRemove);
  confirmingBulk.value = null;
}

// Load more drops the focus (the button is disabled while it works): put it back, on the button if
// there is more to load, else on the first new row's checkbox, else on the page title.
const loadMoreButton = ref<InstanceType<typeof AppButton> | null>(null);
const heading = ref<HTMLHeadingElement | null>(null);
// Acknowledging removes the button and moves the row, so the keyboard focus would otherwise fall to the page.
// It lands on the next open row's Acknowledge, or the title when this was the last open one.
async function acknowledge(alert: Alert): Promise<void> {
  const open = rows.value.filter(needsAck);
  const next = open[open.findIndex((item) => item.id === alert.id) + 1];
  const result = await alerts.ack(alert.id);
  if (!result.ok) return;
  await nextTick();
  const button = next ? document.querySelector<HTMLElement>(`[data-testid="alerts-page-ack-${next.id}"]`) : null;
  (button ?? heading.value)?.focus();
}
/** A removal takes the focused control with it (the menu goes when nothing matches any more): park the focus on the title. */
async function keepFocus(): Promise<void> {
  await nextTick();
  if (document.activeElement === null || document.activeElement === document.body) heading.value?.focus();
}
async function loadMore(): Promise<void> {
  const before = new Set(alerts.byId.keys());
  await alerts.loadMore();
  await nextTick();
  if (alerts.hasMore || alerts.paging.failed) {
    loadMoreButton.value?.$el.focus();
    return;
  }
  const first = rows.value.find((a) => !before.has(a.id));
  const box = first ? document.querySelector<HTMLElement>(`[data-testid="data-table-select-${first.id}"]`) : null;
  (box ?? heading.value)?.focus();
}
</script>

<template>
  <div class="page">
    <main
      class="main"
      aria-labelledby="alerts-page-heading"
    >
      <h1
        id="alerts-page-heading"
        ref="heading"
        tabindex="-1"
      >
        Alerts
      </h1>
      <p
        v-if="outcome"
        :class="outcome.failed ? 'err' : 'ok'"
        :role="outcome.failed ? 'alert' : 'status'"
        data-testid="alerts-page-outcome"
      >
        {{ outcome.text }}
      </p>
      <DataTable
        :columns="columns"
        :rows="rows"
        :row-key="(alert: Alert) => alert.id"
        caption="Alerts"
        :selectable="canAck || canRemove"
        :row-group="group"
        :row-dimmed="(alert: Alert) => group(alert) > 0"
        :row-label="rowLabel"
        :loading="loading"
        :error="alerts.loadError.failed ? 'Could not load the alerts' : ''"
        retryable
        :reset-on="[alerts.filter.severity, alerts.filter.droneId, alerts.filter.openOnly, search].join('|')"
        empty-message="No alerts"
        @retry="void alerts.refetch()"
      >
        <template #filters>
          <AppSelect
            id="alerts-page-severity"
            label="Severity"
            :model-value="alerts.filter.severity"
            :options="severityOptions"
            data-testid="alerts-page-filter-severity"
            @update:model-value="alerts.setFilter({ severity: $event as SeverityFilter })"
          />
          <SegmentedControl
            label="Show"
            :model-value="alerts.filter.openOnly ? 'open' : 'all'"
            :options="openOptions"
            @update:model-value="alerts.setFilter({ openOnly: $event === 'open' })"
          />
          <AppSelect
            id="alerts-page-drone"
            label="Drone"
            :model-value="alerts.filter.droneId"
            :options="droneOptions"
            data-testid="alerts-page-filter-drone"
            @update:model-value="alerts.setFilter({ droneId: $event })"
          />
          <div class="search-field">
            <label for="alerts-page-search">Search</label>
            <input
              id="alerts-page-search"
              v-model="search"
              type="search"
              class="search"
              placeholder="Message or code"
              data-testid="alerts-page-search"
            >
          </div>
          <!-- What the filters match can be removed in one go; the menu is there only while something matches. -->
          <RemoveFilteredAlerts
            v-if="canRemove"
            @removed="void keepFocus()"
          />
        </template>

        <template #bulk="{ keys, clear }">
          <AppButton
            v-if="canAck"
            size="sm"
            :loading="working"
            :disabled="byKey(keys).filter(needsAck).length === 0"
            data-testid="alerts-page-ack-selected"
            @click="void ackSelected(keys, clear)"
          >
            Acknowledge selected
          </AppButton>
          <AppButton
            v-if="canRemove"
            size="sm"
            variant="danger"
            :disabled="working"
            data-testid="alerts-page-remove-selected"
            @click="askToRemoveSelected(keys, clear)"
          >
            Remove selected
          </AppButton>
        </template>

        <!-- Drone text is untrusted: every cell is interpolated, never HTML. -->
        <template #cell-severity="{ row }">
          <StatusChip
            :state="row.severity"
            :tone="TONE[row.severity]"
          />
        </template>
        <template #cell-alert="{ row }">
          <AppTooltip :text="row.code">
            <template #default="{ id }">
              <strong
                tabindex="0"
                :aria-describedby="id"
                :data-testid="`alerts-page-code-${row.id}`"
              >{{ alertTitle(row.code) }}</strong>
            </template>
          </AppTooltip>
          <div
            v-if="alertDetail(row)"
            class="message"
          >
            {{ alertDetail(row) }}
          </div>
          <div
            v-if="home.offers(row) && home.blocked(row)"
            class="muted"
            :data-testid="`alerts-page-go-home-reason-${row.id}`"
          >
            Go home is unavailable: {{ home.blocked(row) }}.
          </div>
          <!-- A NACK carries drone text: interpolated like the message. -->
          <p
            v-if="home.outcomes.value.get(row.id)"
            :class="home.outcomes.value.get(row.id)?.failed ? 'err' : 'sent'"
            :role="home.outcomes.value.get(row.id)?.failed ? 'alert' : 'status'"
            :data-testid="`alerts-page-go-home-result-${row.id}`"
          >
            {{ home.outcomes.value.get(row.id)?.text }}
          </p>
        </template>
        <template #cell-drone="{ row }">
          <RouterLink
            v-if="fleet.drones.has(row.drone_id)"
            :to="{ name: 'drone', params: { id: row.drone_id } }"
          >{{ droneName(row.drone_id) }}</RouterLink>
          <template v-else>
            {{ droneName(row.drone_id) }}
          </template>
        </template>
        <template #cell-raised="{ row }">
          <RelTime :iso="row.raised_at" />
        </template>
        <template #cell-status="{ row }">
          <span :data-testid="`alerts-page-status-${row.id}`">
            <template v-if="row.cleared_at">
              Cleared <RelTime :iso="row.cleared_at" />
            </template>
            <template v-else-if="row.acknowledged_at">
              <AppTooltip :text="!ackedByYou(row) && row.acknowledged_by ? `User ${row.acknowledged_by}` : ''">
                <template #default="{ id }">
                  <span
                    :tabindex="!ackedByYou(row) && row.acknowledged_by ? 0 : undefined"
                    :aria-describedby="id"
                  >{{ statusText(row) }}</span>
                </template>
              </AppTooltip>
              · <RelTime :iso="row.acknowledged_at" />
            </template>
            <template v-else>Open</template>
          </span>
        </template>
        <template #cell-actions="{ row }">
          <span class="actions">
            <AppButton
              v-if="home.offers(row)"
              variant="primary"
              size="sm"
              :loading="home.going(row)"
              :disabled="home.blocked(row) !== null"
              :reason="home.blocked(row) ?? undefined"
              :aria-label="`Go home: ${droneName(row.drone_id)}, ${alertTitle(row.code)}`"
              :data-testid="`alerts-page-go-home-${row.id}`"
              @click="void home.send(row)"
            >
              Go home
            </AppButton>
            <AppButton
              v-if="canAck && needsAck(row)"
              size="sm"
              :loading="alerts.acking.has(row.id)"
              :aria-label="`Acknowledge ${alertTitle(row.code)} on ${droneName(row.drone_id)}`"
              :data-testid="`alerts-page-ack-${row.id}`"
              @click="void acknowledge(row)"
            >
              Acknowledge
            </AppButton>
            <RowMenu
              v-if="canRemove"
              :label="`More actions for ${alertTitle(row.code)} on ${droneName(row.drone_id)}`"
              :items="[{ key: 'remove', label: 'Remove', tone: 'danger', disabled: alerts.removing.has(row.id) }]"
              :testid="`alerts-page-menu-${row.id}`"
              @select="confirming = row"
            />
          </span>
          <p
            v-if="alerts.ackError.get(row.id)"
            class="err"
            role="alert"
          >
            {{ alerts.ackError.get(row.id) }}
          </p>
          <p
            v-if="alerts.removeError.get(row.id)"
            class="err"
            role="alert"
          >
            {{ alerts.removeError.get(row.id) }}
          </p>
        </template>
      </DataTable>
      <p
        v-if="alerts.hasMore"
        class="more"
        role="status"
        data-testid="alerts-page-more"
      >
        More alerts exist than the ones loaded. Search, sorting and counts cover only what is loaded.
        <AppButton
          ref="loadMoreButton"
          size="sm"
          :loading="alerts.paging.loading"
          data-testid="alerts-page-load-more"
          @click="void loadMore()"
        >
          Load more
        </AppButton>
      </p>
      <p
        v-if="alerts.paging.failed"
        class="err"
        role="alert"
      >
        Could not load more alerts
      </p>
    </main>
    <ConfirmDialog
      :open="confirming !== null"
      title="Remove this alert?"
      confirm-label="Remove"
      :busy="confirming !== null && alerts.removing.has(confirming.id)"
      testid="alerts-page-remove-dialog"
      @confirm="void removeOne()"
      @cancel="confirming = null"
    >
      <p v-if="confirming">
        <strong>{{ alertTitle(confirming.code) }}</strong> on <strong>{{ droneName(confirming.drone_id) }}</strong> is removed for
        everyone. This cannot be undone.
      </p>
    </ConfirmDialog>
    <ConfirmDialog
      :open="confirmingBulk !== null"
      :title="`Remove ${confirmingBulk?.length ?? 0} ${plural(confirmingBulk?.length ?? 0)}?`"
      confirm-label="Remove"
      :busy="working"
      testid="alerts-page-remove-selected-dialog"
      @confirm="void removeSelected()"
      @cancel="confirmingBulk = null"
    >
      <p>
        <strong>{{ confirmingBulk?.length ?? 0 }}</strong> selected {{ plural(confirmingBulk?.length ?? 0) }}
        are removed for everyone. This cannot be undone.
      </p>
    </ConfirmDialog>
  </div>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px;
  flex: 1;
}
.main {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
h1 {
  margin: 0;
  font-size: var(--text-xl);
}
.search-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.search-field label {
  font-size: var(--text-xs);
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.search {
  height: 32px;
  min-width: 200px;
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  padding: 0 8px;
  font: inherit;
}
.search:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.message {
  overflow-wrap: anywhere;
}
.muted {
  color: var(--muted);
}
.sent {
  margin: 4px 0 0;
}
.err {
  margin: 4px 0 0;
  color: var(--crit);
}
.ok {
  margin: 0;
}
.more {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  color: var(--muted);
}
</style>
