<script setup lang="ts">
// The Fleet page: every drone in a table, from the same store and live socket as the map page.
// Controls are hidden by role only; the server decides on every call.
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import type { DroneLiveState } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppHeader from "../components/AppHeader.vue";
import AppSelect from "../components/AppSelect.vue";
import BatteryBar from "../components/BatteryBar.vue";
import { runBulk, type Step } from "../components/bulkRun";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import DataTable from "../components/DataTable.vue";
import type { Column } from "../components/dataTable";
import { formatAgo, formatTimestamp, NO_DATA } from "../components/format";
import SandboxChip from "../components/SandboxChip.vue";
import StatusChip from "../components/StatusChip.vue";
import { batteryBand, linkChip, type BatteryBand, type Tone } from "../components/status";
import { missionTitle } from "../missions/title";
import { useAuthStore } from "../stores/auth";
import { useFleetStore, type FleetDrone } from "../stores/fleet";
import { useMissionsStore } from "../stores/missions";
import { namespaceOf } from "../stores/namespace";
import { useSandboxStore } from "../stores/sandbox";

const auth = useAuthStore();
const fleet = useFleetStore();
const missions = useMissionsStore();
const sandbox = useSandboxStore();

const canDelete = computed(() => auth.can("drone:admin"));
const emptyMessage = computed(() =>
  auth.can("sandbox:use") ? "No drones. Start a simulation with New simulation in the top bar" : "No drones",
);

// Same lifecycle as the map page: load, open the socket, a sandbox for those who have one, stop on leaving.
onMounted(() => {
  void fleet.loadAll();
  // Not load(): that one follows the map panel's filter, and the Mission column needs every live mission.
  void missions.loadLive();
  fleet.startRealtime();
  if (auth.can("sandbox:use")) void sandbox.init();
});
onBeforeUnmount(() => {
  clearInterval(ticker);
  if (!auth.token) return;
  sandbox.leave();
  fleet.stopRealtime();
});
// Another account can take over this page (a refresh after signing in elsewhere in this browser).
watch(
  () => auth.user?.id,
  (id, before) => {
    if (id && before) void fleet.loadAll();
  },
);

// "Last seen" is relative: it ages while the page is open.
const now = ref(Date.now());
const ticker = setInterval(() => (now.value = Date.now()), 10_000);

const loading = computed(() => !fleet.loaded.done && !fleet.loaded.failed);

const STATES = ["LANDED", "ARMED", "TAKING_OFF", "HOVERING", "FLYING", "RETURNING", "LANDING"] as const;
const stateOf = (drone: FleetDrone): string => drone.state?.flight_state ?? NO_DATA;
const missionOf = (drone: FleetDrone): string => {
  const live = missions.liveOf(drone.id);
  if (live) return missionTitle(live);
  const last = drone.state?.mission_id ? missions.byId.get(drone.state.mission_id) : undefined;
  return last ? `Last: ${missionTitle(last)}` : "—";
};
const seenAt = (drone: FleetDrone): string | null => drone.state?.last_seen_at ?? null;
const batteryOf = (drone: FleetDrone): number | null => drone.state?.battery_pct ?? null;
const STATE_TONE: Partial<Record<NonNullable<DroneLiveState["flight_state"]>, Tone>> = { LANDED: "neutral", ARMED: "neutral" };
const stateTone = (drone: FleetDrone): Tone =>
  drone.state?.flight_state ? (STATE_TONE[drone.state.flight_state] ?? "ok") : "neutral";

// The namespace column is for those who see more than one (admins). Decided on all the drones, so the
// columns do not jump while a filter is typed.
const manyNamespaces = computed(() => new Set(fleet.list.map((d) => namespaceOf(d.id))).size > 1);

const columns = computed<Column<FleetDrone>[]>(() => [
  { key: "name", header: "Name", sortable: true, cell: (d) => d.name },
  { key: "id", header: "ID", sortable: true, cell: (d) => d.id },
  { key: "state", header: "State", sortable: true, cell: stateOf },
  { key: "battery", header: "Battery", sortable: true, cell: (d) => String(batteryOf(d) ?? ""), sortValue: (d) => batteryOf(d) ?? -1 },
  {
    key: "seen",
    header: "Last seen",
    sortable: true,
    cell: (d) => formatAgo(seenAt(d), now.value),
    sortValue: (d) => (seenAt(d) ? Date.parse(seenAt(d)!) : 0),
  },
  { key: "mission", header: "Mission", sortable: true, cell: missionOf },
  ...(manyNamespaces.value ? [{ key: "namespace", header: "Namespace", sortable: true, cell: (d: FleetDrone) => namespaceOf(d.id) }] : []),
  { key: "actions", header: "Actions" },
]);

// Filters: all client-side, over the drones we hold.
const search = ref("");
const state = ref("ALL");
const band = ref<"ALL" | BatteryBand>("ALL");
const stateOptions = [
  { value: "ALL", label: "All states" },
  ...STATES.map((value) => ({ value, label: value })),
  { value: "NONE", label: NO_DATA },
];
const bandOptions = [
  { value: "ALL", label: "All batteries" },
  { value: "low", label: "Low (under 20%)" },
  { value: "medium", label: "Medium (20 to 50%)" },
  { value: "high", label: "High (over 50%)" },
  { value: "unknown", label: NO_DATA },
];

const rows = computed(() => {
  const text = search.value.trim().toLowerCase();
  return fleet.list.filter((d) => {
    if (state.value !== "ALL" && (d.state?.flight_state ?? "NONE") !== state.value) return false;
    if (band.value !== "ALL" && batteryBand(batteryOf(d)) !== band.value) return false;
    return !text || d.name.toLowerCase().includes(text) || d.id.toLowerCase().includes(text);
  });
});

const plural = (count: number): string => (count === 1 ? "drone" : "drones");
const nameOf = (id: string): string => fleet.drones.get(id)?.name ?? id;

// One drone: Delete asks first.
const confirming = shallowRef<FleetDrone | null>(null);
async function deleteOne(): Promise<void> {
  const drone = confirming.value;
  if (!drone) return;
  await fleet.remove(drone.id);
  confirming.value = null;
}

// Several: the same single-drone calls, one after the other, through the shared bulk runner.
const confirmingBulk = shallowRef<string[] | null>(null);
const working = ref(false);
const outcome = ref<{ text: string; failed: boolean } | null>(null);
let clearAfterDelete: (keys?: string[]) => void = () => undefined;

function askToDeleteSelected(keys: string[], clear: (keys?: string[]) => void): void {
  confirmingBulk.value = keys.filter((key) => fleet.drones.has(key));
  clearAfterDelete = clear;
}

async function deleteSelected(): Promise<void> {
  const ids = confirmingBulk.value;
  if (!ids) return;
  working.value = true;
  outcome.value = null;
  const result = await runBulk("Deleted", "delete", "drone", ids, (id): Promise<Step> => fleet.remove(id));
  working.value = false;
  clearAfterDelete(result.done);
  outcome.value = { text: result.text, failed: result.failed };
  confirmingBulk.value = null;
}
</script>

<template>
  <div class="page">
    <AppHeader>
      <SandboxChip />
    </AppHeader>
    <main
      class="main"
      aria-labelledby="drones-page-heading"
    >
      <h1 id="drones-page-heading">
        Fleet
      </h1>
      <p
        v-if="outcome"
        :class="outcome.failed ? 'err' : 'ok'"
        :role="outcome.failed ? 'alert' : 'status'"
        data-testid="drones-page-outcome"
      >
        {{ outcome.text }}
      </p>
      <DataTable
        :columns="columns"
        :rows="rows"
        :row-key="(drone: FleetDrone) => drone.id"
        caption="Drones"
        :selectable="canDelete"
        :row-label="(drone: FleetDrone) => `Select ${drone.name}`"
        :loading="loading"
        :error="fleet.loaded.failed ? 'Could not load the drones' : ''"
        retryable
        :reset-on="[state, band, search].join('|')"
        :empty-message="emptyMessage"
        @retry="void fleet.loadAll()"
      >
        <template #filters>
          <AppSelect
            id="drones-page-state"
            v-model="state"
            label="State"
            :options="stateOptions"
            data-testid="drones-page-filter-state"
          />
          <AppSelect
            id="drones-page-battery"
            :model-value="band"
            label="Battery"
            :options="bandOptions"
            data-testid="drones-page-filter-battery"
            @update:model-value="band = $event as 'ALL' | BatteryBand"
          />
          <div class="search-field">
            <label for="drones-page-search">Search</label>
            <input
              id="drones-page-search"
              v-model="search"
              type="search"
              class="search"
              placeholder="Name or id"
              data-testid="drones-page-search"
            >
          </div>
        </template>

        <template #bulk="{ keys, clear }">
          <AppButton
            v-if="canDelete"
            size="sm"
            variant="danger"
            :disabled="working"
            data-testid="drones-page-delete-selected"
            @click="askToDeleteSelected(keys, clear)"
          >
            Delete selected
          </AppButton>
        </template>

        <!-- Drone names are untrusted: every cell is interpolated, never HTML. -->
        <template #cell-state="{ row }">
          <span class="chips">
            <StatusChip
              :text="stateOf(row)"
              :tone="stateTone(row)"
            />
            <StatusChip
              v-if="row.state?.link === 'LOST'"
              v-bind="linkChip(row)"
            />
          </span>
        </template>
        <template #cell-battery="{ row }">
          <BatteryBar :pct="batteryOf(row)" />
        </template>
        <template #cell-seen="{ row }">
          <time
            :datetime="seenAt(row) ?? undefined"
            :title="formatTimestamp(seenAt(row))"
          >{{ formatAgo(seenAt(row), now) }}</time>
          <!-- The tooltip is for the mouse; this is the same time for keyboard, touch and screen reader users. -->
          <span class="sr">, {{ formatTimestamp(seenAt(row)) }}</span>
        </template>
        <template #cell-actions="{ row }">
          <span class="actions">
            <RouterLink
              :to="{ name: 'drone', params: { id: row.id } }"
              class="open"
              :aria-label="`Open on map: ${row.name}`"
              :data-testid="`drones-page-open-${row.id}`"
            >
              Open on map
            </RouterLink>
            <AppButton
              v-if="canDelete"
              size="sm"
              variant="danger"
              :loading="fleet.removing.has(row.id)"
              :aria-label="`Delete ${row.name}`"
              :data-testid="`drones-page-delete-${row.id}`"
              @click="confirming = row"
            >
              Delete
            </AppButton>
          </span>
          <p
            v-if="fleet.removeError.get(row.id)"
            class="err"
            role="alert"
          >
            {{ fleet.removeError.get(row.id) }}
          </p>
        </template>
      </DataTable>
    </main>
    <ConfirmDialog
      :open="confirming !== null"
      title="Delete this drone?"
      confirm-label="Delete"
      :busy="confirming !== null && fleet.removing.has(confirming.id)"
      testid="drones-page-delete-dialog"
      @confirm="void deleteOne()"
      @cancel="confirming = null"
    >
      <p v-if="confirming">
        {{ confirming.name }} is removed from the fleet. It is a soft delete: its id is never reused, and its
        history is kept.
      </p>
    </ConfirmDialog>
    <ConfirmDialog
      :open="confirmingBulk !== null"
      :title="`Delete ${confirmingBulk?.length ?? 0} ${plural(confirmingBulk?.length ?? 0)}?`"
      confirm-label="Delete"
      :busy="working"
      testid="drones-page-delete-selected-dialog"
      @confirm="void deleteSelected()"
      @cancel="confirmingBulk = null"
    >
      <p>
        {{ confirmingBulk?.length ?? 0 }} selected {{ plural(confirmingBulk?.length ?? 0) }}
        are removed from the fleet. It is a soft delete: ids are never reused.
      </p>
      <ul class="names">
        <li
          v-for="id in (confirmingBulk ?? []).slice(0, 5)"
          :key="id"
        >
          {{ nameOf(id) }}
        </li>
      </ul>
    </ConfirmDialog>
  </div>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px;
  min-height: 100vh;
}
.main {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
h1 {
  margin: 0;
  font-size: 18px;
}
.search-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.search-field label {
  font-size: 11px;
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.search {
  height: 32px;
  min-width: 200px;
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 0 8px;
  font: inherit;
}
.search:focus-visible,
.open:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.chips,
.actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.open {
  color: var(--accent);
}
.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
.names {
  margin: 8px 0 0;
  padding-left: 18px;
}
.err {
  margin: 4px 0 0;
  color: var(--crit);
}
.ok {
  margin: 0;
}
</style>
