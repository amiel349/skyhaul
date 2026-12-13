<script setup lang="ts">
// The Fleet page: every drone in a table, from the same store and live socket as the map page.
// Read-only: the only action is to open a drone on the map, from anywhere on its row.
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import type { DroneLiveState } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppIcon from "../components/AppIcon.vue";
import AppSelect from "../components/AppSelect.vue";
import BatteryBar from "../components/BatteryBar.vue";
import DataTable from "../components/DataTable.vue";
import type { Column } from "../components/dataTable";
import EmptyState from "../components/EmptyState.vue";
import { formatAgo, humanize, NO_DATA } from "../components/format";
import RelTime from "../components/RelTime.vue";
import StatusChip from "../components/StatusChip.vue";
import { batteryBand, linkChip, type BatteryBand, type Tone } from "../components/status";
import { useAuthStore } from "../stores/auth";
import { useEtaStore } from "../stores/eta";
import { useFleetStore, type FleetDrone } from "../stores/fleet";
import { useMissionsStore } from "../stores/missions";
import { namespaceOf } from "../stores/namespace";
import { useSandboxStore } from "../stores/sandbox";

const auth = useAuthStore();
const fleet = useFleetStore();
const eta = useEtaStore();
const missions = useMissionsStore();
const sandbox = useSandboxStore();
const router = useRouter();
// The header owns the New simulation dialog: the shell opens it when the page asks (as the chat drawer does).
const emit = defineEmits<{ newSimulation: [] }>();

// Only a sandbox user with no drones at all is offered a simulation; a filter that matches nothing is not "no drones".
// Not before the sandbox store has answered: until then a run may be starting or running that it does not know yet.
const offerSimulation = computed(() => auth.can("sandbox:use") && sandbox.available && fleet.list.length === 0);
const emptyMessage = computed(() => (fleet.list.length > 0 ? "No drones match these filters" : "No drones"));
const emptyText = computed(() =>
  sandbox.changing === "starting"
    ? "Simulation is starting… Drones appear when it is running."
    : sandbox.changing === "stopping"
      ? "Simulation is stopping… Start a new one when it has stopped."
      : "No drones. Start a simulation to see some.",
);
const openOnMap = (drone: FleetDrone): void => void router.push({ name: "drone", params: { id: drone.id } });

// Same lifecycle as the map page: load, open the socket, a sandbox for those who have one, stop on leaving.
onMounted(() => {
  void fleet.loadAll();
  // Not load(): that one follows the map panel's filter, and the Mission column needs every live mission.
  void missions.loadLive();
  fleet.startRealtime();
  if (auth.can("sandbox:use")) void sandbox.init();
});
onBeforeUnmount(() => {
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

const loading = computed(() => !fleet.loaded.done && !fleet.loaded.failed);

const STATES = ["LANDED", "ARMED", "TAKING_OFF", "HOVERING", "FLYING", "RETURNING", "LANDING"] as const;
const stateOf = (drone: FleetDrone): string => (drone.state?.flight_state ? humanize(drone.state.flight_state) : NO_DATA);
const missionOf = (drone: FleetDrone): string => {
  const live = missions.liveOf(drone.id);
  if (live) return missions.titleOf(live);
  const last = drone.state?.mission_id ? missions.byId.get(drone.state.mission_id) : undefined;
  return last ? `Last: ${missions.titleOf(last)}` : "—";
};
const lost = (drone: FleetDrone): boolean => drone.state?.link === "LOST";
const remainingOf = (drone: FleetDrone): number | null => drone.state?.est_remaining_s ?? null;
const batteryTitle = (drone: FleetDrone): string | undefined =>
  lost(drone) ? `Last known battery, as of ${formatAgo(seenAt(drone) ?? drone.state?.ts, Date.now())}` : undefined;
const seenAt = (drone: FleetDrone): string | null => drone.state?.last_seen_at ?? null;
const batteryOf = (drone: FleetDrone): number | null => drone.state?.battery_pct ?? null;
const STATE_TONE: Partial<Record<NonNullable<DroneLiveState["flight_state"]>, Tone>> = { LANDED: "neutral", ARMED: "neutral" };
const stateTone = (drone: FleetDrone): Tone =>
  drone.state?.flight_state ? (STATE_TONE[drone.state.flight_state] ?? "accent") : "neutral";

// The namespace column is for those who see more than one (admins). Decided on all the drones, so the
// columns do not jump while a filter is typed.
const manyNamespaces = computed(() => new Set(fleet.list.map((d) => namespaceOf(d.id))).size > 1);

const columns = computed<Column<FleetDrone>[]>(() => [
  { key: "name", header: "Name", sortable: true, cell: (d) => d.name },
  { key: "state", header: "State", sortable: true, cell: stateOf },
  { key: "battery", header: "Battery", sortable: true, cell: (d) => String(batteryOf(d) ?? ""), sortValue: (d) => batteryOf(d) ?? -1 },
  {
    key: "seen",
    header: "Last seen",
    sortable: true,
    cell: (d) => seenAt(d) ?? "",
    sortValue: (d) => (seenAt(d) ? Date.parse(seenAt(d)!) : 0),
  },
  { key: "eta", header: "Time to target", cell: (d) => eta.forDrone(d.id) ?? "" },
  { key: "mission", header: "Mission", sortable: true, cell: missionOf },
  ...(manyNamespaces.value ? [{ key: "namespace", header: "Namespace", sortable: true, cell: (d: FleetDrone) => namespaceOf(d.id) }] : []),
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

</script>

<template>
  <div class="page">
    <main
      class="main"
      aria-labelledby="drones-page-heading"
    >
      <h1 id="drones-page-heading">
        Fleet
      </h1>
      <DataTable
        :columns="columns"
        :rows="rows"
        :row-key="(drone: FleetDrone) => drone.id"
        caption="Drones"
        :loading="loading"
        :error="fleet.loaded.failed ? 'Could not load the drones' : ''"
        retryable
        :reset-on="[state, band, search].join('|')"
        :empty-message="emptyMessage"
        openable
        open-hint="Press Enter to open the drone on the map"
        @open="openOnMap"
        @retry="void fleet.loadAll()"
      >
        <template
          v-if="offerSimulation"
          #empty
        >
          <EmptyState
            icon="spark"
            :text="emptyText"
            testid="drones-page-empty"
          >
            <AppButton
              v-if="!sandbox.changing"
              variant="primary"
              size="sm"
              data-testid="drones-page-new-simulation"
              @click="emit('newSimulation')"
            >
              New simulation
            </AppButton>
          </EmptyState>
        </template>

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

        <!-- Drone names are untrusted: every cell is interpolated, never HTML. -->
        <template #cell-state="{ row }">
          <span class="chips">
            <StatusChip
              :state="row.state?.flight_state ?? 'NO_DATA'"
              :tone="stateTone(row)"
            />
            <StatusChip
              v-if="row.state?.link === 'LOST'"
              v-bind="linkChip(row)"
            />
          </span>
        </template>
        <template #cell-name="{ row }">
          <span class="name">
            <span class="title">{{ row.name }}</span>
            <!-- The id is for lookup, not for scanning: shown on hover and focus of the row; it stays in the DOM and is searchable. -->
            <small
              class="id mono"
              :data-testid="`drones-page-id-${row.id}`"
            >{{ row.id }}</small>
          </span>
          <span
            class="hint"
            aria-hidden="true"
          >Open on map <AppIcon
            name="pin"
            :size="16"
          /></span>
        </template>
        <template #cell-battery="{ row }">
          <BatteryBar
            :pct="batteryOf(row)"
            :remaining-s="remainingOf(row)"
            :dimmed="lost(row)"
            :last-known="lost(row)"
            :title="batteryTitle(row)"
          />
        </template>
        <template #cell-seen="{ row }">
          <RelTime :iso="seenAt(row)" />
        </template>
      </DataTable>
    </main>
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
.chips {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.name {
  display: inline-flex;
  flex-direction: column;
}
.id {
  color: var(--muted);
  font-size: var(--text-xs);
  opacity: 0;
}
.hint {
  display: none;
  align-items: center;
  gap: var(--space-1);
  margin-left: var(--space-2);
  color: var(--accent);
  font-size: var(--text-xs);
  white-space: nowrap;
  opacity: 0;
}
/* The id and "Open on map" appear on the row under the mouse or focus; on touch they are always there. */
:deep(tr:hover) .id,
:deep(tr:focus-within) .id,
:deep(tr:hover) .hint,
:deep(tr:focus-within) .hint {
  opacity: 1;
}
:deep(tr:hover) .hint,
:deep(tr:focus-within) .hint {
  display: inline-flex;
}
@media (pointer: coarse) {
  .id,
  .hint {
    opacity: 1;
  }
}
</style>
