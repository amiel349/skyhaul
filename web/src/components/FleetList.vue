<script setup lang="ts">
import { computed } from "vue";
import type { FleetDrone } from "../stores/fleet";
import { useEtaStore } from "../stores/eta";
import { useFleetStore } from "../stores/fleet";
import { useFleetFilterStore, type LinkFilter } from "../stores/fleetFilter";
import { useSelectionStore } from "../stores/selection";
import { DELAYED } from "../eta/display";
import BatteryBar from "./BatteryBar.vue";
import EmptyState from "./EmptyState.vue";
import { formatAgo, humanize } from "./format";
import SegmentedControl, { type SegmentOption } from "./SegmentedControl.vue";
import StatusChip from "./StatusChip.vue";
import { useNow } from "./useNow";

const fleet = useFleetStore();
const eta = useEtaStore();
const filter = useFleetFilterStore();
const selection = useSelectionStore();
const now = useNow();

// UP needs no filter: a healthy drone is the normal case. The segmented control only narrows to the lost ones.
const LINK_OPTIONS: SegmentOption<LinkFilter>[] = [
  { value: "ALL", label: "All", testid: "fleet-filter-all" },
  { value: "LOST", label: "Lost", testid: "fleet-filter-lost" },
];
const link = computed<LinkFilter>({
  get: () => (filter.link === "LOST" ? "LOST" : "ALL"),
  set: (value) => (filter.link = value),
});

const lost = (drone: FleetDrone): boolean => drone.state?.link === "LOST";
/** The last battery of a drone that lost its link stays on screen, dimmed, with its age in the tooltip. */
const batteryTitle = (drone: FleetDrone): string | undefined =>
  lost(drone) ? `Last known battery, as of ${formatAgo(drone.state?.last_seen_at ?? drone.state?.ts, now.value)}` : undefined;
// The id is for lookup, not for scanning: it is in the tooltip and the search, and read out with the name.
const rowTitle = (drone: FleetDrone): string => `${drone.name} (${drone.id})`;
const etaOf = (drone: FleetDrone): string | null => eta.forDrone(drone.id);
</script>

<template>
  <section
    class="rail"
    aria-labelledby="fleet-heading"
  >
    <h2 id="fleet-heading">
      Fleet <small data-testid="fleet-count">{{ filter.visible.length }}</small>
    </h2>
    <div class="filters">
      <input
        v-model="filter.query"
        type="search"
        class="search"
        placeholder="Search name or id"
        aria-label="Search drones by name or id"
        data-testid="fleet-search"
      >
      <SegmentedControl
        v-model="link"
        label="Link filter"
        :options="LINK_OPTIONS"
      />
    </div>
    <p
      v-if="fleet.loaded.failed"
      class="msg err"
      role="alert"
      data-testid="fleet-error"
    >
      Could not load the drones
    </p>
    <EmptyState
      v-else-if="fleet.loaded.done && fleet.list.length === 0"
      icon="info"
      text="No drones yet"
      role="status"
      testid="fleet-empty"
    />
    <p
      v-else-if="fleet.list.length > 0 && filter.visible.length === 0"
      class="msg"
      role="status"
      data-testid="fleet-no-match"
    >
      No drones match
    </p>
    <ul
      class="fleet"
      data-testid="fleet-list"
    >
      <li
        v-for="drone in filter.visible"
        :key="drone.id"
      >
        <button
          type="button"
          class="row"
          :title="rowTitle(drone)"
          :aria-pressed="selection.selectedId === drone.id"
          :data-selected="selection.selectedId === drone.id"
          :data-testid="`fleet-row-${drone.id}`"
          @click="selection.select(drone.id)"
        >
          <span class="identity">
            <span
              class="name"
              :data-testid="`fleet-row-name-${drone.id}`"
            >{{ drone.name }}</span>
            <StatusChip
              v-if="lost(drone)"
              state="LOST"
              tone="crit"
              text="Link lost"
              :testid="`fleet-row-chip-${drone.id}`"
            />
          </span>
          <span class="sr">ID {{ drone.id }}.</span>
          <span
            v-if="!drone.state"
            class="waiting"
            data-state="NO_DATA"
            :data-testid="`fleet-row-state-${drone.id}`"
          >Waiting for telemetry</span>
          <template v-else>
            <span class="sub">
              <span
                class="state"
                :data-state="drone.state.flight_state ?? 'NO_DATA'"
                :data-testid="`fleet-row-state-${drone.id}`"
              >{{ drone.state.flight_state ? humanize(drone.state.flight_state) : "Waiting for telemetry" }}</span>
              <span
                v-if="etaOf(drone) !== null"
                class="eta"
                :data-testid="`fleet-row-eta-${drone.id}`"
              >ETA <StatusChip
                v-if="etaOf(drone) === DELAYED"
                state="DELAYED"
                tone="warn"
                text="Delayed"
              /><template v-else>{{ etaOf(drone) }}</template></span>
            </span>
            <BatteryBar
              v-if="drone.state.battery_pct != null"
              :class="{ dim: lost(drone) }"
              :title="batteryTitle(drone)"
              :pct="drone.state.battery_pct"
              :testid="`fleet-row-battery-${drone.id}`"
            />
          </template>
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.rail {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
h2 {
  margin: 0;
  padding: var(--space-3) var(--space-3) var(--space-1);
  font-size: var(--text-lg);
  font-weight: 600;
}
h2 small {
  font-size: var(--text-sm);
  font-weight: 400;
  color: var(--muted);
}
/* The search and the filter stay put while the list scrolls under them. */
.filters {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-1) var(--space-2) var(--space-2);
}
.search {
  flex: 1;
  height: 32px;
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  padding: 0 var(--space-2);
  font: inherit;
  font-size: var(--text-sm);
  min-width: 0;
}
.search:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.msg {
  margin: 0;
  padding: var(--space-2) var(--space-3);
  font-size: var(--text-sm);
  color: var(--muted);
}
.err {
  color: var(--crit);
}
.fleet {
  list-style: none;
  margin: 0;
  padding: var(--space-1) var(--space-2) var(--space-2);
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  min-height: 0;
  max-height: 40vh;
  overflow-y: auto;
}
/* Reserve the first line for identity. Telemetry can wrap without displacing the name. */
.row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 2px var(--space-2);
  width: 100%;
  min-height: 44px;
  text-align: left;
  font: inherit;
  color: var(--ink);
  background: none;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  padding: var(--space-1) var(--space-2);
  cursor: pointer;
}
.row:hover {
  background: var(--hover);
}
.row:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: -2px;
}
.row[aria-pressed="true"] {
  background: var(--accent-soft);
  border-color: var(--accent);
}
.identity {
  display: flex;
  flex: 0 0 100%;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 2px var(--space-2);
}
.name {
  font-size: var(--text-sm);
  font-weight: 500;
  overflow-wrap: anywhere;
}
.sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
  color: var(--muted);
  font-size: var(--text-xs);
}
.waiting {
  flex-basis: 100%;
  color: var(--muted);
  font-size: var(--text-xs);
}
.state {
  white-space: nowrap;
}
.eta {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  white-space: nowrap;
}
/* Lost link: the last battery stays, but quieter. */
.dim :deep(.bar) {
  opacity: 0.5;
}
.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
@media (min-width: 1001px) {
  .fleet {
    max-height: none;
  }
}
</style>
