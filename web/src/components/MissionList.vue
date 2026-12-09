<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import type { Mission } from "../api/types";
import { missionBlockedReason } from "../commands/availability";
import { useAuthStore } from "../stores/auth";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { isLive, isRemovable, useMissionsStore, type MissionStateFilter } from "../stores/missions";
import AppButton from "./AppButton.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import AppSelect from "./AppSelect.vue";
import { formatTimestamp } from "./format";
import { ABORT_FIRST, REMOVED_ELSEWHERE, removalText } from "../missions/removal";
import { missionTitle } from "../missions/title";
import { MISSION_STATES, missionChip, progressText } from "./missionView";
import StatusChip from "./StatusChip.vue";

const auth = useAuthStore();
const connection = useConnectionStore();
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

/** Why a planned mission cannot be launched now (the same reasons as in its page), or null. */
const blockedReason = (mission: Mission): string | null =>
  missionBlockedReason(fleet.drones.get(mission.drone_id)?.state ?? null, connection.status === "live");

/** The mission whose Delete was pressed and waits for a yes. It closes by itself if the mission is removed meanwhile. */
const deletingId = ref<string | null>(null);
const deleting = computed(() => (deletingId.value ? missions.byId.get(deletingId.value) : undefined));
const canRemove = computed(() => auth.can("mission:remove"));
const waitingDrone = (mission: Mission): string | null =>
  missions.waiting.has(mission.id) ? droneName(mission.drone_id) : null;

async function focusHeading(): Promise<void> {
  await nextTick();
  document.getElementById("mission-list-heading")?.focus();
}

/** Our own delete is running: the row leaving is its result, not someone else's removal. */
let ownDelete = false;

async function removeMission(): Promise<void> {
  const id = deletingId.value;
  if (!id || missions.removing.has(id)) return;
  ownDelete = true;
  const result = await missions.remove(id);
  ownDelete = false;
  deletingId.value = null;
  // The row is gone: the heading keeps the focus in the list (a failed delete gives it back to the button).
  if (result.ok) await focusHeading();
}

// The mission left while its dialog was open and not by our delete: someone else removed it.
watch(deleting, (now, before) => {
  if (now !== undefined || before === undefined || ownDelete || missions.byId.has(before.id)) return;
  deletingId.value = null;
  missions.removedNotice = REMOVED_ELSEWHERE;
  void focusHeading();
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
    <h3
      id="mission-list-heading"
      tabindex="-1"
    >
      All missions
    </h3>
    <p
      class="muted"
      role="status"
      data-testid="mission-list-notice"
    >
      {{ missions.removedNotice }}
    </p>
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
          <span class="name">{{ missionTitle(mission) }}</span>
          <StatusChip v-bind="missionChip(mission.state)" />
          <span class="meta">{{ droneName(mission.drone_id) }}, {{ summary(mission) }}</span>
          <span class="meta">{{ formatTimestamp(mission.created_at) }}</span>
        </button>
        <template v-if="mission.state === 'PLANNED' && auth.can('mission:write')">
          <p
            v-if="blockedReason(mission)"
            :id="`mission-launch-blocked-${mission.id}`"
            class="warn"
            role="status"
            :data-testid="`mission-launch-blocked-${mission.id}`"
          >
            Launch is unavailable: {{ blockedReason(mission) }}.
          </p>
          <AppButton
            size="sm"
            variant="primary"
            :loading="missions.pending.get(mission.id) === 'start'"
            :disabled="missions.pending.has(mission.id) || missions.removing.has(mission.id) || blockedReason(mission) !== null"
            :aria-label="`Launch ${missionTitle(mission)}`"
            :aria-describedby="blockedReason(mission) ? `mission-launch-blocked-${mission.id}` : undefined"
            :data-testid="`mission-launch-${mission.id}`"
            @click="void missions.act(mission.id, 'start')"
          >
            Launch
          </AppButton>
        </template>
        <template v-if="canRemove && (isRemovable(mission.state) || isLive(mission.state))">
          <p
            v-if="isLive(mission.state)"
            :id="`mission-delete-blocked-${mission.id}`"
            class="muted"
            :data-testid="`mission-delete-blocked-${mission.id}`"
          >
            {{ ABORT_FIRST }}<span class="sr-only"> for {{ missionTitle(mission) }}</span>
          </p>
          <AppButton
            size="sm"
            variant="danger"
            :disabled="missions.removing.has(mission.id)"
            :aria-disabled="isLive(mission.state) ? 'true' : undefined"
            :aria-label="`Delete ${missionTitle(mission)}`"
            :aria-describedby="isLive(mission.state) ? `mission-delete-blocked-${mission.id}` : undefined"
            :data-testid="`mission-delete-${mission.id}`"
            @click="!isLive(mission.state) && (deletingId = mission.id)"
          >
            Delete
          </AppButton>
        </template>
        <p
          v-if="missions.removeError.get(mission.id)"
          class="err"
          role="alert"
          :data-testid="`mission-delete-error-${mission.id}`"
        >
          {{ missions.removeError.get(mission.id) }}
        </p>
        <p
          v-if="missions.actionError.get(mission.id) && mission.state === 'PLANNED'"
          class="err"
          role="alert"
          :data-testid="`mission-launch-error-${mission.id}`"
        >
          {{ missions.actionError.get(mission.id) }}
        </p>
      </li>
    </ul>
    <ConfirmDialog
      :open="deleting !== undefined"
      title="Delete the mission?"
      confirm-label="Delete"
      :busy="deleting ? missions.removing.has(deleting.id) : false"
      :confirm-disabled="deleting ? isLive(deleting.state) : false"
      testid="mission-list-delete-dialog"
      @confirm="removeMission"
      @cancel="deletingId = null"
    >
      {{ deleting ? removalText(deleting, waitingDrone(deleting)) : "" }}
    </ConfirmDialog>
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
  font-size: var(--text-md);
}
.filters {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
li {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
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
  border-radius: var(--radius-md);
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
  font-size: var(--text-xs);
  color: var(--muted);
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
.muted,
.err,
.warn {
  margin: 0;
  font-size: var(--text-xs);
}
.warn {
  color: var(--warn);
}
.muted {
  color: var(--muted);
}
.err {
  color: var(--crit);
}
</style>
