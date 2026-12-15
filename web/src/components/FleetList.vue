<script setup lang="ts">
import { computed } from "vue";
import { useAuthStore } from "../stores/auth";
import type { FleetDrone } from "../stores/fleet";
import { useEtaStore } from "../stores/eta";
import { OUTCOMES, useFlightOutcomesStore } from "../stores/flightOutcomes";
import { useFleetStore } from "../stores/fleet";
import { useFleetFilterStore, type LinkFilter } from "../stores/fleetFilter";
import { useSandboxStore } from "../stores/sandbox";
import { useSelectionStore } from "../stores/selection";
import { DELAYED } from "../eta/display";
import BatteryBar from "./BatteryBar.vue";
import AppButton from "./AppButton.vue";
import EmptyState from "./EmptyState.vue";
import { formatAgo, humanize } from "./format";
import RelTime from "./RelTime.vue";
import { sandboxLine, sandboxLook } from "./sandboxLook";
import SegmentedControl, { type SegmentOption } from "./SegmentedControl.vue";
import StatusChip from "./StatusChip.vue";
import { useNow } from "./useNow";

const auth = useAuthStore();
const fleet = useFleetStore();
const sandbox = useSandboxStore();
const eta = useEtaStore();
const filter = useFleetFilterStore();
const selection = useSelectionStore();
const now = useNow();
const outcomes = useFlightOutcomesStore();
// A visitor's drones are their simulation: when it is not running, the empty list says so, with the
// button that starts it again. Not before the first answer about it, and not for the welcome (a card
// over the map says that).
const sandboxState = computed(() => {
  if (!auth.isVisitor || !sandbox.ready || sandbox.screen === "welcome") return null;
  return sandboxLook(sandbox.screen, sandbox.sandbox?.error ?? null, sandbox.problem?.message ?? "");
});
const rows = computed(() => filter.visible.map((drone) => ({ drone, outcome: outcomes.forDrone(drone.id) })));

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
      v-else-if="sandboxState && fleet.list.length === 0"
      :icon="sandboxState.icon"
      :text="sandboxLine(sandboxState)"
      role="status"
      testid="fleet-simulation"
      :data-state="sandbox.screen"
    >
      <AppButton
        v-if="sandboxState.action"
        variant="primary"
        data-testid="fleet-simulation-action"
        @click="void sandbox.retry()"
      >
        {{ sandboxState.action }}
      </AppButton>
    </EmptyState>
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
        v-for="{ drone, outcome } in rows"
        :key="drone.id"
      >
        <button
          type="button"
          class="row"
          :title="rowTitle(drone)"
          :aria-pressed="selection.selectedId === drone.id"
          :data-selected="selection.selectedId === drone.id"
          :data-testid="`fleet-row-${drone.id}`"
          @click="selection.select(drone.id, { centre: true })"
        >
          <span class="details">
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
            <span
              v-else
              class="sub"
            >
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
          </span>
          <BatteryBar
            v-if="drone.state?.battery_pct != null"
            class="row-battery"
            :dimmed="lost(drone)"
            :title="batteryTitle(drone)"
            :pct="drone.state.battery_pct"
            :testid="`fleet-row-battery-${drone.id}`"
          />
          <!-- Its own line under the name and status, across the whole row, so it stays on one line. -->
          <StatusChip
            v-if="outcome"
            class="outcome"
            :state="outcome.kind"
            :tone="OUTCOMES[outcome.kind].tone"
            :text="OUTCOMES[outcome.kind].text"
            :testid="`fleet-row-outcome-${drone.id}`"
          >
            <template v-if="outcome.kind === 'ARRIVED'">
              <span
                class="sep"
                aria-hidden="true"
              >·</span>
              <RelTime
                :iso="outcome.at"
                :focusable="false"
              />
            </template>
          </StatusChip>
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
.row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 116px;
  align-items: center;
  gap: var(--space-1) var(--space-2);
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
.details {
  display: grid;
  gap: var(--space-1);
  justify-items: start;
  min-width: 0;
}
.identity {
  display: flex;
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
  color: var(--muted);
  font-size: var(--text-xs);
}
.eta {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-1);
}
.identity :deep(.chip) {
  max-width: 100%;
  height: auto;
  min-height: 20px;
  flex-wrap: wrap;
  white-space: normal;
}
/* The outcome spans the row under the name and status (the battery keeps its column beside them).
   One line: at the narrowest panel it ends in an ellipsis; the whole text stays in the DOM, so the
   row's accessible name keeps it. A block, not a flex box, so text-overflow applies. */
.row .outcome {
  grid-column: 1 / -1;
  justify-self: start;
  display: block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  line-height: 18px;
}
.outcome :deep(.dot) {
  display: inline-block;
  vertical-align: middle;
  margin-right: 6px;
}
.outcome .sep {
  margin: 0 var(--space-1);
}
.row-battery :deep(.bar) {
  flex: none;
  width: 24px;
}
.row-battery :deep(.level) {
  gap: var(--space-1);
}
.row-battery :deep(.text) {
  width: 12ch;
  text-align: right;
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
