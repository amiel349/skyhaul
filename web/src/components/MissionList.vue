<script setup lang="ts">
import { computed, onMounted } from "vue";
import type { Mission } from "../api/types";
import { useFleetStore } from "../stores/fleet";
import { useMissionsStore, type MissionStateFilter } from "../stores/missions";
import AppSelect from "./AppSelect.vue";
import { formatTimestamp } from "./format";
import { MISSION_STATES, missionChip, progressText } from "./missionView";
import StatusChip from "./StatusChip.vue";

const fleet = useFleetStore();
const missions = useMissionsStore();

onMounted(() => void missions.load());

const droneName = (id: string): string => fleet.drones.get(id)?.name ?? id;
const stateOptions = [{ value: "ALL", label: "All states" }, ...MISSION_STATES.map((s) => ({ value: s, label: s }))];
const droneOptions = computed(() => {
  const ids = new Set<string>(fleet.drones.keys());
  for (const mission of missions.byId.values()) ids.add(mission.drone_id);
  if (missions.filter.droneId) ids.add(missions.filter.droneId);
  return [
    { value: "", label: "All drones" },
    ...[...ids].sort().map((id) => ({ value: id, label: droneName(id) })),
  ];
});

const summary = (mission: Mission): string => {
  const count = mission.waypoints.length;
  const points = `${count} ${count === 1 ? "waypoint" : "waypoints"}`;
  return mission.state === "ACTIVE" ? `${points}, ${progressText(mission.progress_pct)}` : points;
};
</script>

<template>
  <section
    class="list"
    aria-labelledby="mission-list-heading"
    data-testid="mission-list"
  >
    <h3 id="mission-list-heading">
      All missions
    </h3>
    <div class="filters">
      <AppSelect
        :model-value="missions.filter.state"
        label="State"
        :options="stateOptions"
        data-testid="mission-filter-state"
        @update:model-value="missions.setFilter({ state: $event as MissionStateFilter })"
      />
      <AppSelect
        :model-value="missions.filter.droneId"
        label="Drone"
        :options="droneOptions"
        data-testid="mission-filter-drone"
        @update:model-value="missions.setFilter({ droneId: $event })"
      />
    </div>
    <p
      v-if="missions.status.failed"
      class="err"
      role="alert"
      data-testid="mission-list-error"
    >
      Could not load the missions
    </p>
    <p
      v-else-if="missions.status.loaded && missions.visible.length === 0"
      class="muted"
      role="status"
      data-testid="mission-list-empty"
    >
      No missions
    </p>
    <ul aria-labelledby="mission-list-heading">
      <li
        v-for="mission in missions.visible"
        :key="mission.id"
      >
        <button
          type="button"
          class="row"
          :data-testid="`mission-row-${mission.id}`"
          @click="missions.open(mission.id)"
        >
          <span class="name">{{ droneName(mission.drone_id) }}</span>
          <StatusChip v-bind="missionChip(mission.state)" />
          <span class="meta">{{ summary(mission) }}</span>
          <span class="meta">{{ formatTimestamp(mission.created_at) }}</span>
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
h3 {
  margin: 0;
  font-size: 14px;
}
.filters {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
ul {
  display: flex;
  flex-direction: column;
  gap: 6px;
  list-style: none;
  margin: 0;
  padding: 0;
}
.row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 10px;
  width: 100%;
  padding: 8px 10px;
  text-align: left;
  background: var(--panel-2);
  border: 1px solid var(--line);
  border-radius: 6px;
  cursor: pointer;
}
.row:hover {
  border-color: var(--accent);
}
.name {
  margin-right: auto;
  min-width: 0;
  overflow-wrap: anywhere;
}
.meta {
  font-size: 12px;
  color: var(--muted);
}
.muted,
.err {
  margin: 0;
  font-size: 12px;
}
.muted {
  color: var(--muted);
}
.err {
  color: var(--crit);
}
</style>
