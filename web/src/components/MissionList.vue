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
import { ABORT_FIRST, REMOVED_ELSEWHERE, removalParts } from "../missions/removal";
import MissionRenameDialog from "./MissionRenameDialog.vue";
import { MISSION_STATES, missionChip, progressText, whenOf } from "./missionView";
import RelTime from "./RelTime.vue";
import RowMenu, { type RowMenuItem } from "./RowMenu.vue";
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
const canWrite = computed(() => auth.can("mission:write"));
/** The mission whose Rename was chosen in its ⋯ menu. */
const renamingId = ref<string | null>(null);
const renaming = computed(() => (renamingId.value ? missions.byId.get(renamingId.value) : undefined));

/** The ⋯ menu of a row: Open on map, Rename, and Delete with its reason inside while the mission is live. */
function menuItems(mission: Mission): RowMenuItem[] {
  const items: RowMenuItem[] = [{ key: "open", label: "Open on map" }];
  if (canWrite.value) items.push({ key: "rename", label: "Rename" });
  if (canRemove.value && (isRemovable(mission.state) || isLive(mission.state))) {
    const live = isLive(mission.state);
    items.push({
      key: "delete",
      label: "Delete",
      tone: "danger",
      disabled: live || missions.removing.has(mission.id),
      reason: live ? ABORT_FIRST : undefined,
    });
  }
  return items;
}

function onMenu(mission: Mission, key: string): void {
  if (key === "open") missions.open(mission.id);
  else if (key === "rename") renamingId.value = mission.id;
  else if (key === "delete") deletingId.value = mission.id;
}

async function closeRename(renamed: boolean): Promise<void> {
  renamingId.value = null;
  if (renamed) await focusHeading();
}
const waitingDrone = (mission: Mission): string | null =>
  missions.waiting.has(mission.id) ? droneName(mission.drone_id) : null;
const deleteCopy = computed(() =>
  deleting.value ? removalParts(deleting.value, waitingDrone(deleting.value), missions.titleOf(deleting.value)) : null,
);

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
  const base = droneName(mission.drone_id);
  return mission.state === "ACTIVE" && mission.progress_pct !== null ? `${base} · ${progressText(mission.progress_pct)}` : base;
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
        <div class="line">
          <button
            type="button"
            class="row"
            :data-testid="`mission-row-${mission.id}`"
            @click="missions.open(mission.id)"
          >
            <span class="name">{{ missions.titleOf(mission) }}</span>
            <StatusChip v-bind="missionChip(mission.state)" />
            <span class="meta">
              {{ summary(mission) }} ·
              {{ whenOf(mission).verb }}
              <RelTime
                :iso="whenOf(mission).iso"
                :focusable="false"
              />
            </span>
          </button>
          <AppButton
            v-if="mission.state === 'PLANNED' && canWrite"
            size="sm"
            :loading="missions.pending.get(mission.id) === 'start'"
            :disabled="missions.pending.has(mission.id) || missions.removing.has(mission.id) || blockedReason(mission) !== null"
            :reason="blockedReason(mission) ? `Launch is unavailable: ${blockedReason(mission)}.` : undefined"
            :aria-label="`Launch ${missions.titleOf(mission)}`"
            :data-testid="`mission-launch-${mission.id}`"
            @click="void missions.act(mission.id, 'start')"
          >
            Launch
          </AppButton>
          <RowMenu
            :label="`More actions for ${missions.titleOf(mission)}`"
            :items="menuItems(mission)"
            :testid="`mission-menu-${mission.id}`"
            @select="onMenu(mission, $event)"
          />
        </div>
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
      <template v-if="deleteCopy">
        <strong>{{ deleteCopy.target }}</strong> {{ deleteCopy.rest }}
      </template>
    </ConfirmDialog>
    <MissionRenameDialog
      :mission="renaming"
      @close="closeRename"
    />
  </section>
</template>

<style scoped>
.list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  min-width: 0;
}
h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
}
.filters {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-2);
}
li {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}
ul {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  list-style: none;
  margin: 0;
  padding: 0;
}
.line {
  display: flex;
  align-items: center;
  gap: var(--space-1);
}
.row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  flex: 1;
  align-items: center;
  gap: 2px var(--space-2);
  min-width: 0;
  padding: var(--space-2) var(--space-3);
  font: inherit;
  color: inherit;
  text-align: left;
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  cursor: pointer;
}
.row:hover {
  background: var(--hover);
}
.row:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.name {
  margin-right: auto;
  min-width: 0;
  font-size: var(--text-sm);
  overflow-wrap: anywhere;
}
.meta {
  grid-column: 1 / -1;
  font-size: var(--text-xs);
  color: var(--muted);
}
.muted,
.err {
  margin: 0;
  font-size: var(--text-xs);
}
.muted {
  color: var(--muted);
}
.err {
  color: var(--crit);
}
</style>
