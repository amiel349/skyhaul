<script setup lang="ts">
// The Missions page: every mission in a table, from the same store and live socket as the map page.
// Controls are hidden by role only; the server decides on every call. Live missions are never deleted
// from here (they must be aborted first), one at a time or in bulk.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useRouter } from "vue-router";
import type { Mission, MissionState } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppSelect from "../components/AppSelect.vue";
import { runBulk } from "../components/bulkRun";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import DataTable from "../components/DataTable.vue";
import type { Column } from "../components/dataTable";
import MissionRenameDialog from "../components/MissionRenameDialog.vue";
import { MISSION_STATES, missionChip, progressText, whenOf } from "../components/missionView";
import RelTime from "../components/RelTime.vue";
import RowMenu, { type RowMenuItem } from "../components/RowMenu.vue";
import AppTooltip from "../components/AppTooltip.vue";
import StatusChip from "../components/StatusChip.vue";
import { missionBlockedReason } from "../commands/availability";
import { ABORT_FIRST, REMOVED_ELSEWHERE, removalParts } from "../missions/removal";
import { useAuthStore } from "../stores/auth";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useEtaStore } from "../stores/eta";
import { isLive, isRemovable, useMissionsStore } from "../stores/missions";
import { useSelectionStore } from "../stores/selection";
import { useSandboxStore } from "../stores/sandbox";

const auth = useAuthStore();
const connection = useConnectionStore();
const fleet = useFleetStore();
const missions = useMissionsStore();
const etaStore = useEtaStore();
const sandbox = useSandboxStore();
const router = useRouter();
const selection = useSelectionStore();
const planLink = computed(() => selection.selectedId
  ? { name: "drone", params: { id: selection.selectedId }, query: { plan: "new" } }
  : { name: "fleet", query: { plan: "new" } });
const mapLink = (mission: Mission) => fleet.drones.has(mission.drone_id)
  ? { name: "drone", params: { id: mission.drone_id }, query: { mission: mission.id } }
  : { name: "fleet", query: { mission: mission.id } };

const canLaunch = computed(() => auth.can("mission:write"));
const canRemove = computed(() => auth.can("mission:remove"));

// The page's own filters. State and drone also narrow what the server is asked for (so an old, long history
// is reachable); the text search works on the rows we hold.
const stateFilter = ref<MissionState | "ALL">("ALL");
const droneFilter = ref("");
const search = ref("");
const query = () => ({
  state: stateFilter.value === "ALL" ? undefined : stateFilter.value,
  droneId: droneFilter.value || undefined,
});

// Same lifecycle as the map page: the drones for the names, the socket for live events, a sandbox for
// those who have one, stop on leaving.
onMounted(() => {
  void fleet.loadAll();
  fleet.startRealtime();
  if (auth.can("sandbox:use")) void sandbox.init();
  void missions.loadAll(query());
});
onBeforeUnmount(() => {
  if (!auth.token) return;
  sandbox.leave();
  fleet.stopRealtime();
});
watch([stateFilter, droneFilter], () => void missions.loadAll(query()));

const loading = computed(() => !missions.listing.loaded && !missions.listing.failed);
const droneName = (id: string): string => fleet.drones.get(id)?.name ?? id;
const titleOf = (mission: Mission): string => missions.titleOf(mission);
const DASH = "—";
const progressOf = (mission: Mission): string => (mission.progress_pct === null ? DASH : progressText(mission.progress_pct));

/** Next stop and end of an ACTIVE mission, from the live telemetry of its drone. */
const etaOf = (mission: Mission): string => {
  const eta = etaStore.forMission(mission);
  return eta ? `next ${eta.nextStop}, end ${eta.end}` : DASH;
};

/**
 * What the When column sorts by: one comparable moment per mission, the latest known (ended, else started, else
 * created). The cell shows the same moment with its verb, so the order matches what a row says.
 */
const whenSortValue = (m: Mission): string => m.ended_at ?? m.started_at ?? m.created_at;

const columns = computed<Column<Mission>[]>(() => [
  { key: "title", header: "Mission", sortable: true, cell: titleOf },
  { key: "drone", header: "Drone", sortable: true, cell: (m) => droneName(m.drone_id) },
  { key: "state", header: "State", sortable: true, cell: (m) => m.state },
  {
    key: "progress",
    header: "Progress",
    sortable: true,
    cell: progressOf,
    sortValue: (m) => m.progress_pct ?? -1,
  },
  { key: "eta", header: "Time left", cell: etaOf },
  { key: "when", header: "When", sortable: true, cell: (m) => `${whenOf(m).verb} ${whenOf(m).iso}`, sortValue: whenSortValue },
  { key: "actions", header: "Actions" },
]);

const stateOptions = [
  { value: "ALL", label: "All states" },
  ...MISSION_STATES.map((state) => ({ value: state, label: state })),
];
const droneOptions = computed(() => {
  const ids = new Set<string>(fleet.drones.keys());
  for (const mission of missions.byId.values()) ids.add(mission.drone_id);
  if (droneFilter.value) ids.add(droneFilter.value);
  return [{ value: "", label: "All drones" }, ...[...ids].sort().map((id) => ({ value: id, label: droneName(id) }))];
});

const newestFirst = (a: Mission, b: Mission): number =>
  a.created_at !== b.created_at ? (a.created_at < b.created_at ? 1 : -1) : a.id < b.id ? 1 : -1;
const rows = computed(() => {
  const text = search.value.trim().toLowerCase();
  return [...missions.byId.values()]
    .filter(
      (m) =>
        (stateFilter.value === "ALL" || m.state === stateFilter.value) &&
        (droneFilter.value === "" || m.drone_id === droneFilter.value) &&
        (!text || titleOf(m).toLowerCase().includes(text) || droneName(m.drone_id).toLowerCase().includes(text)),
    )
    .sort(newestFirst);
});

const listingKey = (): string => [stateFilter.value, droneFilter.value, search.value].join("|");
const hasMore = computed(
  () => missions.listing.cursor !== null && missions.listing.forKey === JSON.stringify([query().state, query().droneId]),
);

const plural = (count: number): string => (count === 1 ? "mission" : "missions");
const rowLabel = (mission: Mission): string => `Select ${titleOf(mission)}`;
/** The table disables the checkbox of a live mission, so it never reaches a bulk delete. */
const lockedReason = (mission: Mission): string | null => (isLive(mission.state) ? `${ABORT_FIRST} for ${titleOf(mission)}` : null);

/** Why a planned mission cannot be launched now (the same reasons as in the mission's page), or null. */
const blockedReason = (mission: Mission): string | null =>
  missionBlockedReason(fleet.drones.get(mission.drone_id)?.state ?? null, connection.status === "live");

// One mission: Delete asks first. The dialog follows the store's copy of the mission, so its text and its
// confirm button change if the mission goes live meanwhile, and it closes if someone else removes it.
const deletingId = ref<string | null>(null);
const deleting = computed(() => (deletingId.value ? missions.byId.get(deletingId.value) : undefined));
/** The ⋯ menu of a row: Open on map, Rename, and Delete with its reason inside while the mission is live. */
function menuItems(mission: Mission): RowMenuItem[] {
  const items: RowMenuItem[] = [{ key: "open", label: "Open on map" }];
  if (canLaunch.value) items.push({ key: "rename", label: "Rename" });
  if (canRemove.value) {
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
/** The mission whose Rename was chosen in its ⋯ menu. */
const renamingId = ref<string | null>(null);
const renaming = computed(() => (renamingId.value ? missions.byId.get(renamingId.value) : undefined));
function onMenu(mission: Mission, key: string): void {
  if (key === "open") void router.push(mapLink(mission));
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
  deleting.value ? removalParts(deleting.value, waitingDrone(deleting.value), titleOf(deleting.value)) : null,
);
/** After a delete the row (and the button that opened the dialog) is gone: the heading keeps the focus on the page. */
async function focusHeading(): Promise<void> {
  await nextTick();
  heading.value?.focus();
}
/** Our own delete is running: the row leaving is its result, not someone else's removal. */
let ownDelete = false;
async function deleteOne(): Promise<void> {
  const id = deletingId.value;
  if (!id || missions.removing.has(id)) return;
  ownDelete = true;
  const result = await missions.remove(id);
  ownDelete = false;
  deletingId.value = null;
  // A failed delete leaves the row: the dialog gives the focus back to its Delete button.
  if (result.ok) await focusHeading();
}
watch(deleting, (now, before) => {
  if (now !== undefined || before === undefined || ownDelete || missions.byId.has(before.id)) return;
  deletingId.value = null;
  missions.removedNotice = REMOVED_ELSEWHERE;
  void focusHeading();
});

// Several: the same single-mission calls, one after the other, through the shared runner.
const confirmingBulk = shallowRef<{ ids: string[]; liveSkipped: number; waitingPlans: number } | null>(null);
const working = ref(false);
const outcome = ref<{ text: string; failed: boolean } | null>(null);
let clearAfterDelete: (keys?: string[]) => void = () => undefined;

/** The missions of `keys` that may be deleted now, and how many live ones were left out. */
function split(keys: readonly string[]): { ids: string[]; liveSkipped: number; waitingPlans: number } {
  const held = keys.map((key) => missions.byId.get(key)).filter((m): m is Mission => m !== undefined);
  return {
    ids: held.filter((m) => isRemovable(m.state)).map((m) => m.id),
    // Plans that launch by themselves when their drone lands: deleting one cancels that launch.
    waitingPlans: held.filter((m) => isRemovable(m.state) && missions.waiting.has(m.id)).length,
    liveSkipped: held.filter((m) => !isRemovable(m.state)).length,
  };
}

function askToDeleteSelected(keys: string[], clear: (keys?: string[]) => void): void {
  confirmingBulk.value = split(keys);
  clearAfterDelete = clear;
}

async function deleteSelected(): Promise<void> {
  const asked = confirmingBulk.value;
  if (!asked) return;
  working.value = true;
  outcome.value = null;
  // A mission may have gone live since it was selected: remove() checks its state again right before the
  // call and does not send it (it counts as not deleted, with the reason).
  const result = await runBulk("Deleted", "delete", "mission", asked.ids, async (id) => {
    // The store itself refuses a live mission without sending anything (LIVE_REMOVE_MESSAGE).
    return await missions.remove(id);
  });
  working.value = false;
  clearAfterDelete(result.done);
  const skipped = asked.liveSkipped;
  const note = skipped > 0 ? ` ${skipped} live ${plural(skipped)} skipped: abort them first.` : "";
  outcome.value = { text: result.text + note, failed: result.failed || skipped > 0 };
  confirmingBulk.value = null;
  await focusHeading();
}

// Load more drops the focus (the button is disabled while it works): put it back, on the button if there
// is more to load, else on the first new row's checkbox, else on the page title.
const loadMoreButton = ref<InstanceType<typeof AppButton> | null>(null);
const heading = ref<HTMLHeadingElement | null>(null);
async function loadMore(): Promise<void> {
  const before = new Set(missions.byId.keys());
  await missions.loadMore(query());
  await nextTick();
  if (hasMore.value || missions.listing.moreFailed) {
    loadMoreButton.value?.$el.focus();
    return;
  }
  const first = rows.value.find((m) => !before.has(m.id));
  const box = first ? document.querySelector<HTMLElement>(`[data-testid="data-table-select-${first.id}"]`) : null;
  (box ?? heading.value)?.focus();
}
</script>

<template>
  <div class="page">
    <main
      class="main"
      aria-labelledby="missions-page-heading"
    >
      <div class="head">
        <h1
          id="missions-page-heading"
          ref="heading"
          tabindex="-1"
        >
          Missions
        </h1>
        <AppButton
          v-if="canLaunch"
          variant="primary"
          :to="planLink"
          data-testid="missions-page-new"
        >
          New mission
        </AppButton>
      </div>
      <!-- Always in the page, so a screen reader hears the notice when it comes; out of the flow while empty. -->
      <p
        class="muted"
        :class="{ quiet: !missions.removedNotice }"
        role="status"
        data-testid="missions-page-notice"
      >
        {{ missions.removedNotice }}
      </p>
      <p
        v-if="outcome"
        :class="outcome.failed ? 'err' : 'ok'"
        :role="outcome.failed ? 'alert' : 'status'"
        data-testid="missions-page-outcome"
      >
        {{ outcome.text }}
      </p>
      <DataTable
        :columns="columns"
        :rows="rows"
        :row-key="(mission: Mission) => mission.id"
        caption="Missions"
        :selectable="canRemove"
        :row-label="rowLabel"
        :row-locked-reason="lockedReason"
        bulk-replaces-filters
        :loading="loading"
        :error="missions.listing.failed ? 'Could not load the missions' : ''"
        retryable
        :reset-on="listingKey()"
        empty-message="No missions"
        @retry="void missions.loadAll(query())"
      >
        <template #cell-title="{ row }">
          <RouterLink :to="mapLink(row)">{{ titleOf(row) }}</RouterLink>
        </template>
        <template #filters>
          <AppSelect
            id="missions-page-state"
            label="State"
            :model-value="stateFilter"
            :options="stateOptions"
            data-testid="missions-page-filter-state"
            @update:model-value="stateFilter = $event as MissionState | 'ALL'"
          />
          <AppSelect
            id="missions-page-drone"
            label="Drone"
            :model-value="droneFilter"
            :options="droneOptions"
            data-testid="missions-page-filter-drone"
            @update:model-value="droneFilter = $event"
          />
          <div class="search-field">
            <label for="missions-page-search">Search</label>
            <input
              id="missions-page-search"
              v-model="search"
              type="search"
              class="search"
              placeholder="Mission or drone"
              data-testid="missions-page-search"
            >
          </div>
        </template>

        <template #bulk="{ keys, clear }">
          <AppButton
            v-if="canRemove"
            size="sm"
            variant="danger"
            :disabled="working"
            data-testid="missions-page-delete-selected"
            @click="askToDeleteSelected(keys, clear)"
          >
            Delete selected
          </AppButton>
        </template>

        <!-- Mission names are untrusted text: every cell is interpolated, never HTML. -->
        <template #cell-state="{ row }">
          <StatusChip
            v-bind="missionChip(row.state)"
            :testid="`missions-page-state-${row.id}`"
          />
        </template>
        <template #cell-when="{ row }">
          {{ whenOf(row).verb }}
          <RelTime :iso="whenOf(row).iso" />
        </template>
        <template #cell-actions="{ row }">
          <span class="actions">
            <AppButton
              v-if="canLaunch && row.state === 'PLANNED'"
              size="sm"
              :loading="missions.pending.get(row.id) === 'start'"
              :disabled="missions.pending.has(row.id) || missions.removing.has(row.id) || blockedReason(row) !== null"
              :reason="blockedReason(row) ? `Launch is unavailable: ${blockedReason(row)}.` : undefined"
              :aria-label="`Launch ${titleOf(row)}`"
              :data-testid="`missions-page-launch-${row.id}`"
              @click="void missions.act(row.id, 'start')"
            >
              Launch
            </AppButton>
            <RowMenu
              :label="`More actions for ${titleOf(row)}`"
              :items="menuItems(row)"
              :testid="`missions-page-menu-${row.id}`"
              @select="onMenu(row, $event)"
            />
          </span>
          <p
            v-if="missions.actionError.get(row.id) && row.state === 'PLANNED'"
            class="err"
            role="alert"
          >
            {{ missions.actionError.get(row.id) }}
          </p>
          <p
            v-if="missions.removeError.get(row.id)"
            class="err"
            role="alert"
          >
            {{ missions.removeError.get(row.id) }}
          </p>
        </template>
      </DataTable>
      <p
        v-if="hasMore"
        class="more"
        role="status"
        data-testid="missions-page-more"
      >
        <AppTooltip text="More missions exist than the ones loaded. Search, sorting and counts cover only what is loaded.">
          <template #default="{ id }">
            <span
              tabindex="0"
              :aria-describedby="id"
              class="more-text"
            >Showing {{ rows.length }} of more</span>
          </template>
        </AppTooltip>
        <span aria-hidden="true">·</span>
        <AppButton
          ref="loadMoreButton"
          size="sm"
          :loading="missions.listing.loading"
          data-testid="missions-page-load-more"
          @click="void loadMore()"
        >
          Load more
        </AppButton>
      </p>
      <p
        v-if="missions.listing.moreFailed"
        class="err"
        role="alert"
      >
        Could not load more missions
      </p>
    </main>
    <ConfirmDialog
      :open="deleting !== undefined"
      title="Delete the mission?"
      confirm-label="Delete"
      :busy="deleting ? missions.removing.has(deleting.id) : false"
      :confirm-disabled="deleting ? isLive(deleting.state) : false"
      testid="missions-page-delete-dialog"
      @confirm="void deleteOne()"
      @cancel="deletingId = null"
    >
      <p v-if="deleteCopy">
        <strong>{{ deleteCopy.target }}</strong> {{ deleteCopy.rest }}
      </p>
    </ConfirmDialog>
    <MissionRenameDialog
      :mission="renaming"
      @close="closeRename"
    />
    <ConfirmDialog
      :open="confirmingBulk !== null"
      :title="`Delete ${confirmingBulk?.ids.length ?? 0} ${plural(confirmingBulk?.ids.length ?? 0)}?`"
      confirm-label="Delete"
      :busy="working"
      :confirm-disabled="(confirmingBulk?.ids.length ?? 0) === 0"
      testid="missions-page-delete-selected-dialog"
      @confirm="void deleteSelected()"
      @cancel="confirmingBulk = null"
    >
      <p>
        <strong>{{ confirmingBulk?.ids.length ?? 0 }}</strong> selected {{ plural(confirmingBulk?.ids.length ?? 0) }}
        are deleted for everyone: planned ones were never launched, finished ones are hidden from the lists.
      </p>
      <p v-if="(confirmingBulk?.waitingPlans ?? 0) > 0">
        {{ confirmingBulk?.waitingPlans }} of them {{ confirmingBulk?.waitingPlans === 1 ? "is a plan" : "are plans" }}
        waiting to launch when {{ confirmingBulk?.waitingPlans === 1 ? "its drone lands" : "their drones land" }}:
        deleting {{ confirmingBulk?.waitingPlans === 1 ? "it" : "them" }} cancels {{ confirmingBulk?.waitingPlans === 1 ? "that launch" : "those launches" }}.
      </p>
      <p v-if="(confirmingBulk?.liveSkipped ?? 0) > 0">
        {{ confirmingBulk?.liveSkipped }} live {{ plural(confirmingBulk?.liveSkipped ?? 0) }} skipped: abort them first.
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
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2) var(--space-3);
}
h1 {
  margin: 0;
  font-size: var(--text-xl);
}
.quiet {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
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
p {
  margin: 4px 0 0;
}
.muted {
  color: var(--muted);
}
.err {
  color: var(--crit);
}
.ok {
  margin: 0;
}
.more {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin: 0;
  color: var(--muted);
}
.more-text {
  border-radius: var(--radius-sm);
}
.more-text:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
</style>
