<script setup lang="ts">
// One mission: state, progress, the drone's link, the actions its state allows, its history and,
// while this is shown, its route on the map.
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from "vue";
import type { MissionAbortAction } from "../api/types";
import { missionBlockedReason } from "../commands/availability";
import { useAuthStore } from "../stores/auth";
import { useConnectionStore } from "../stores/connection";
import { useEtaStore } from "../stores/eta";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { isFinal, useMissionsStore } from "../stores/missions";
import AppButton from "./AppButton.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import { formatTimestamp, NO_DATA } from "./format";
import { ABORT_FIRST, REMOVED_ELSEWHERE, removalText } from "../missions/removal";
import { missionTitle } from "../missions/title";
import { eventText, missionChip, progressText, waypointText } from "./missionView";
import { linkChip } from "./status";
import StatusChip from "./StatusChip.vue";

const ABORT_CHOICES: Record<MissionAbortAction, { label: string; effect: string }> = {
  RETURN_HOME: { label: "Return home", effect: "fly back home" },
  LAND: { label: "Land", effect: "land where it is" },
};

const auth = useAuthStore();
const connection = useConnectionStore();
const fleet = useFleetStore();
const etaStore = useEtaStore();
const mapPick = useMapPickStore();
const missions = useMissionsStore();

const mission = computed(() => (missions.openId ? missions.byId.get(missions.openId) : undefined));
const eta = computed(() => (mission.value ? etaStore.forMission(mission.value) : null));
const drone = computed(() => (mission.value ? fleet.drones.get(mission.value.drone_id) : undefined));
const name = computed(() => drone.value?.name ?? mission.value?.drone_id ?? "");
const link = computed(() => (drone.value ? linkChip(drone.value) : { state: "NO_DATA", text: "No data", tone: "neutral" as const }));
const linkLost = computed(() => drone.value?.state?.link === "LOST");
const history = computed(() => (missions.openId ? (missions.events.get(missions.openId) ?? []) : []));
const pending = computed(() => (missions.openId ? missions.pending.get(missions.openId) : undefined));
const actionError = computed(() => (missions.openId ? missions.actionError.get(missions.openId) : undefined));
const canWrite = computed(() => auth.can("mission:write"));
const canRemove = computed(() => auth.can("mission:remove"));
const title = computed(() => (mission.value ? missionTitle(mission.value) : "Mission"));
const removeError = computed(() => (missions.openId ? missions.removeError.get(missions.openId) : undefined));
const removing = computed(() => (missions.openId ? missions.removing.has(missions.openId) : false));

/** The name is being edited. */
const renaming = ref(false);
const draft = ref("");
const renameError = ref<string | null>(null);
const renameBusy = ref(false);
const nameInput = useTemplateRef<HTMLInputElement>("nameInput");
const deleting = ref(false);
const renameButton = useTemplateRef<InstanceType<typeof AppButton>>("renameButton");
/** Said politely to screen readers after a rename; plain text. */
const renameNotice = ref("");

/** Put the focus back on Rename once the editor has left the page. */
async function focusRename(): Promise<void> {
  await nextTick();
  (renameButton.value?.$el as HTMLElement | undefined)?.focus();
}

async function startRename(): Promise<void> {
  draft.value = mission.value?.name ?? "";
  renameError.value = null;
  renameNotice.value = "";
  renaming.value = true;
  await nextTick();
  nameInput.value?.focus();
}

function stopRename(): void {
  renaming.value = false;
  renameError.value = null;
  void focusRename();
}

/** Blank clears the name (null): the title is then computed from the route. */
async function saveName(): Promise<void> {
  const id = mission.value?.id;
  if (!id || renameBusy.value) return;
  renameBusy.value = true;
  const result = await missions.rename(id, draft.value.trim() || null);
  renameBusy.value = false;
  if (result.ok) {
    renameNotice.value = draft.value.trim() ? `Mission renamed to ${draft.value.trim()}` : "Mission name cleared";
    stopRename();
  } else renameError.value = result.fields?.name?.join(", ") ?? result.message;
}

async function focusListHeading(): Promise<void> {
  // This page is gone with the mission: the list is where the dispatcher continues.
  await nextTick();
  document.getElementById("mission-list-heading")?.focus();
}

/** Our own delete is running: the mission leaving is its result, not someone else's removal. */
let ownDelete = false;

async function removeMission(): Promise<void> {
  const id = mission.value?.id;
  if (!id || removing.value) return;
  ownDelete = true;
  const result = await missions.remove(id);
  ownDelete = false;
  deleting.value = false;
  if (result.ok) await focusListHeading();
}

// The mission left while its dialog was open and not by our delete: someone else removed it.
watch(mission, (now, before) => {
  if (now !== undefined || before === undefined || !deleting.value || ownDelete) return;
  deleting.value = false;
  missions.removedNotice = REMOVED_ELSEWHERE;
  void focusListHeading();
});
const live = computed(() => mission.value?.state === "DISPATCHING" || mission.value?.state === "ACTIVE");
const blocked = computed(() => missionBlockedReason(drone.value?.state ?? null, connection.status === "live"));

/** "Abort" was pressed: the two ways to abort are offered. */
const choosing = ref(false);
/** The way that was picked and waits for a yes. */
const confirming = ref<MissionAbortAction | null>(null);
// Another mission, or one that ended meanwhile, has nothing to confirm.
watch([() => missions.openId, live], () => {
  choosing.value = false;
  confirming.value = null;
});
watch(
  () => missions.openId,
  () => {
    renameNotice.value = "";
    renaming.value = false;
    renameError.value = null;
    deleting.value = false;
  },
);

watch(
  mission,
  (current) => {
    if (!current) return mapPick.setRoute(null);
    const flying = current.state === "ACTIVE" && current.waypoint_index !== null;
    mapPick.setRoute({ points: current.waypoints, current: flying ? current.waypoint_index : null });
  },
  { immediate: true },
);
onBeforeUnmount(() => mapPick.setRoute(null));

function abort(): void {
  const id = mission.value?.id;
  const choice = confirming.value;
  confirming.value = null;
  choosing.value = false;
  if (id && choice) void missions.act(id, "abort", choice);
}
</script>

<template>
  <section
    class="detail"
    aria-labelledby="mission-heading"
    data-testid="mission-detail"
  >
    <AppButton
      size="sm"
      class="back"
      data-testid="mission-back"
      @click="missions.close()"
    >
      Back to missions
    </AppButton>
    <div class="title">
      <h3 id="mission-heading">
        {{ title }}
      </h3>
      <AppButton
        v-if="mission && canWrite && !renaming"
        ref="renameButton"
        size="sm"
        variant="ghost"
        data-testid="mission-rename"
        @click="startRename"
      >
        Rename
      </AppButton>
    </div>
    <p
      class="muted"
      role="status"
      data-testid="mission-rename-notice"
    >
      {{ renameNotice }}
    </p>
    <form
      v-if="mission && renaming"
      class="rename"
      novalidate
      @submit.prevent="saveName"
      @keydown.esc.stop="stopRename"
    >
      <label for="mission-rename-input">Mission name</label>
      <input
        id="mission-rename-input"
        ref="nameInput"
        v-model="draft"
        type="text"
        autocomplete="off"
        maxlength="80"
        :aria-invalid="renameError ? 'true' : 'false'"
        :aria-describedby="renameError ? 'mission-rename-error' : 'mission-rename-help'"
        data-testid="mission-rename-input"
      >
      <span
        id="mission-rename-help"
        class="muted"
      >Leave it empty to use the computed title.</span>
      <span
        v-if="renameError"
        id="mission-rename-error"
        class="err"
        role="alert"
        data-testid="mission-rename-error"
      >{{ renameError }}</span>
      <div class="buttons">
        <AppButton
          type="submit"
          variant="primary"
          size="sm"
          :loading="renameBusy"
          data-testid="mission-rename-save"
        >
          Save name
        </AppButton>
        <AppButton
          size="sm"
          :disabled="renameBusy"
          data-testid="mission-rename-cancel"
          @click="stopRename"
        >
          Cancel
        </AppButton>
      </div>
    </form>
    <p
      v-if="!mission"
      class="muted"
      :role="missions.openError ? 'alert' : 'status'"
    >
      {{ missions.openError ?? (missions.removedNotice || "Loading...") }}
    </p>
    <template v-else>
      <dl class="facts">
        <div>
          <dt>Drone</dt>
          <dd data-testid="mission-drone">
            {{ name }}
          </dd>
        </div>
        <div>
          <dt>State</dt>
          <dd>
            <StatusChip
              v-bind="missionChip(mission.state)"
              testid="mission-state"
            />
          </dd>
        </div>
        <div>
          <dt>Drone link</dt>
          <dd>
            <StatusChip
              v-bind="link"
              testid="mission-link"
            />
          </dd>
        </div>
        <div>
          <dt>Progress</dt>
          <dd data-testid="mission-progress">
            {{ progressText(mission.progress_pct) }}
          </dd>
        </div>
        <div>
          <dt>Waypoint</dt>
          <dd data-testid="mission-waypoint-index">
            {{ waypointText(mission) }}
          </dd>
        </div>
        <template v-if="eta">
          <div>
            <dt>Next stop in</dt>
            <dd
              class="muted"
              data-testid="mission-eta-next"
            >
              {{ eta.nextStop }}
            </dd>
          </div>
          <div>
            <dt>Mission ends in</dt>
            <dd
              class="muted"
              data-testid="mission-eta-end"
            >
              {{ eta.end }}
            </dd>
          </div>
        </template>
      </dl>
      <progress
        v-if="mission.progress_pct !== null"
        max="100"
        :value="mission.progress_pct"
        aria-label="Mission progress"
      />
      <p
        v-if="linkLost && !isFinal(mission.state)"
        class="warn"
        role="status"
        data-testid="mission-link-lost"
      >
        Drone link lost. This is the last progress received.
      </p>
      <p
        v-if="mission.state === 'FAILED'"
        class="warn failed"
        data-testid="mission-failure-reason"
      >
        Failure reason: {{ mission.failure_reason ?? NO_DATA }}
      </p>
      <p
        v-if="missions.waiting.has(mission.id)"
        class="muted"
        role="status"
        data-testid="mission-waiting"
      >
        Launches when {{ name }} lands
      </p>
      <p
        v-if="actionError"
        class="err"
        role="alert"
        data-testid="mission-action-error"
      >
        {{ actionError }}
      </p>
      <p
        v-if="removeError"
        class="err"
        role="alert"
        data-testid="mission-remove-error"
      >
        {{ removeError }}
      </p>
      <template v-if="canWrite && !isFinal(mission.state)">
        <template v-if="mission.state === 'PLANNED'">
          <p
            v-if="blocked"
            id="mission-start-blocked"
            class="warn"
            role="status"
            data-testid="mission-start-blocked"
          >
            Launch is unavailable: {{ blocked }}.
          </p>
          <div class="buttons">
            <AppButton
              variant="primary"
              :loading="pending === 'start'"
              :disabled="pending !== undefined || removing || blocked !== null"
              :aria-describedby="blocked ? 'mission-start-blocked' : undefined"
              data-testid="mission-launch"
              @click="void missions.act(mission.id, 'start')"
            >
              Launch
            </AppButton>
            <AppButton
              :loading="pending === 'cancel'"
              :disabled="pending !== undefined"
              data-testid="mission-cancel"
              @click="void missions.act(mission.id, 'cancel')"
            >
              Cancel mission
            </AppButton>
          </div>
        </template>
        <template v-else-if="live">
          <p
            v-if="missions.abortSent.has(mission.id)"
            class="muted"
            role="status"
            data-testid="mission-abort-sent"
          >
            Abort sent. Waiting for the drone.
          </p>
          <div class="buttons">
            <AppButton
              variant="danger"
              :loading="pending === 'abort'"
              :aria-expanded="choosing ? 'true' : 'false'"
              data-testid="mission-abort"
              @click="choosing = !choosing"
            >
              Abort
            </AppButton>
            <template v-if="choosing">
              <AppButton
                v-for="(choice, action) in ABORT_CHOICES"
                :key="action"
                :disabled="pending !== undefined"
                :data-testid="`mission-abort-${action.toLowerCase().replace('_', '-')}`"
                @click="confirming = action"
              >
                {{ choice.label }}
              </AppButton>
            </template>
          </div>
        </template>
      </template>
      <div
        v-if="canRemove"
        class="buttons"
      >
        <AppButton
          variant="danger"
          :disabled="pending !== undefined || removing"
          :aria-disabled="live ? 'true' : undefined"
          :aria-describedby="live ? 'mission-delete-blocked' : undefined"
          data-testid="mission-delete"
          @click="!live && (deleting = true)"
        >
          Delete mission
        </AppButton>
        <span
          v-if="live"
          id="mission-delete-blocked"
          class="muted"
          data-testid="mission-delete-blocked"
        >{{ ABORT_FIRST }}</span>
      </div>
      <h4 id="mission-timeline-heading">
        Timeline
      </h4>
      <p
        v-if="missions.eventsError.has(mission.id)"
        class="err"
        role="alert"
      >
        Could not load the timeline
      </p>
      <ol
        aria-labelledby="mission-timeline-heading"
        data-testid="mission-timeline"
      >
        <li
          v-for="entry in history"
          :key="entry.id"
          :data-kind="entry.kind"
        >
          <time :datetime="entry.ts">{{ formatTimestamp(entry.ts) }}</time>
          <span>{{ eventText(entry) }}</span>
        </li>
      </ol>
    </template>
    <ConfirmDialog
      :open="confirming !== null"
      title="Abort the mission?"
      confirm-label="Abort mission"
      testid="mission-abort-dialog"
      @confirm="abort"
      @cancel="confirming = null"
    >
      {{ name }} will stop the mission and {{ confirming ? ABORT_CHOICES[confirming].effect : "" }}.
    </ConfirmDialog>
    <ConfirmDialog
      :open="deleting"
      title="Delete the mission?"
      confirm-label="Delete"
      :busy="removing"
      :confirm-disabled="live"
      testid="mission-delete-dialog"
      @confirm="removeMission"
      @cancel="deleting = false"
    >
      {{ mission ? removalText(mission, missions.waiting.has(mission.id) ? name : null) : "" }}
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.back {
  align-self: flex-start;
}
.title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
}
.rename {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
label {
  font-size: var(--text-xs);
  color: var(--muted);
}
input {
  width: 100%;
  min-width: 0;
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  padding: 5px 6px;
  font: inherit;
  font-size: var(--text-xs);
}
input[aria-invalid="true"] {
  border-color: var(--crit);
}
h3,
h4 {
  margin: 0;
  overflow-wrap: anywhere;
}
h3 {
  font-size: var(--text-md);
}
h4 {
  font-size: var(--text-xs);
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 12px;
  margin: 0;
}
dt {
  font-size: var(--text-xs);
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
dd {
  margin: 0;
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
}
progress {
  width: 100%;
  accent-color: var(--accent);
}
p {
  margin: 0;
  font-size: var(--text-xs);
}
.muted {
  color: var(--muted);
}
.err {
  color: var(--crit);
  font-size: var(--text-xs);
}
.warn {
  padding: 8px 10px;
  border: 1px solid var(--warn);
  border-radius: var(--radius-md);
  color: var(--warn);
  overflow-wrap: anywhere;
}
.failed {
  border-color: var(--crit);
  color: var(--crit);
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
ol {
  display: flex;
  flex-direction: column;
  gap: 6px;
  list-style: none;
  margin: 0;
  padding: 0;
  font-size: var(--text-sm);
}
li {
  display: flex;
  flex-direction: column;
  overflow-wrap: anywhere;
}
time {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--muted);
}
</style>
