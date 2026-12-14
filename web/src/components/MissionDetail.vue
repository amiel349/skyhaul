<script setup lang="ts">
// One mission: its title and state in the header, the outcome of a finished one, progress while it flies,
// the actions its state allows (Abort is a menu, Delete is in ⋯ and hidden while live), its history and,
// while this is shown, its route on the map.
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from "vue";
import type { MissionAbort } from "../api/types";
import { missionBlockedReason } from "../commands/availability";
import { useAuthStore } from "../stores/auth";
import { useConnectionStore } from "../stores/connection";
import { useEtaStore } from "../stores/eta";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { isFinal, useMissionsStore } from "../stores/missions";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import CommandForm from "./CommandForm.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import { NO_DATA } from "./format";
import { REMOVED_ELSEWHERE, removalParts } from "../missions/removal";
import { dataText } from "../logs/view";
import AppTooltip from "./AppTooltip.vue";
import { eventText, missionChip, outcomeWord, progressText, stopText, waypointText } from "./missionView";
import Disclosure from "./Disclosure.vue";
import IconButton from "./IconButton.vue";
import RelTime from "./RelTime.vue";
import RowMenu from "./RowMenu.vue";
import StatusChip from "./StatusChip.vue";

type AbortAction = MissionAbort["action"];
const ABORT_CHOICES: Record<AbortAction, { label: string; effect: string }> = {
  RETURN_HOME: { label: "Return home", effect: "fly back home" },
  LAND: { label: "Land", effect: "land where it is" },
  GOTO: { label: "Go to a point", effect: "fly to the selected point" },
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
const linkLost = computed(() => drone.value?.state?.link === "LOST");
const history = computed(() => (missions.openId ? (missions.events.get(missions.openId) ?? []) : []));
const pending = computed(() => (missions.openId ? missions.pending.get(missions.openId) : undefined));
const actionError = computed(() => (missions.openId ? missions.actionError.get(missions.openId) : undefined));
const canWrite = computed(() => auth.can("mission:write"));
const canRemove = computed(() => auth.can("mission:remove"));
const title = computed(() => (mission.value ? missions.titleOf(mission.value) : "Mission"));
const deleteCopy = computed(() =>
  mission.value
    ? removalParts(mission.value, missions.waiting.has(mission.value.id) ? name.value : null, title.value)
    : null,
);
const outcome = computed(() => (mission.value ? outcomeWord(mission.value.state) : null));
const removeError = computed(() => (missions.openId ? missions.removeError.get(missions.openId) : undefined));
const removing = computed(() => (missions.openId ? missions.removing.has(missions.openId) : false));

/** The name is being edited. */
const renaming = ref(false);
const draft = ref("");
const renameError = ref<string | null>(null);
const renameBusy = ref(false);
const nameInput = useTemplateRef<HTMLInputElement>("nameInput");
const deleting = ref(false);
const renameButton = useTemplateRef<InstanceType<typeof IconButton>>("renameButton");
/** Said politely to screen readers after a rename; plain text. */
const renameNotice = ref("");

/** Put the focus back on Rename once the editor has left the page. */
async function focusRename(): Promise<void> {
  await nextTick();
  renameButton.value?.focus();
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
/** Stops start open for a plan; after that the dispatcher's choice stands (launching does not fold the list). */
const stopsOpen = ref(false);
watch(
  () => mission.value?.id,
  () => (stopsOpen.value = mission.value?.state === "PLANNED"),
  { immediate: true },
);
const blocked = computed(() => missionBlockedReason(drone.value?.state ?? null, connection.status === "live"));

/** The way that was picked and waits for a yes. */
const confirming = ref<AbortAction | null>(null);
const redirecting = ref(false);
// Another mission, or one that ended meanwhile, has nothing to confirm.
watch([() => missions.openId, live], () => {
  confirming.value = null;
  redirecting.value = false;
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

const abortItems = Object.entries(ABORT_CHOICES).map(([key, { label }]) => ({ key, label }));
const menuItems = computed(() => [{ key: "delete", label: "Delete mission", tone: "danger" as const, disabled: pending.value !== undefined || removing.value }]);

function chooseAbort(action: string): void {
  if (action === "GOTO") {
    if (redirecting.value) mapPick.start();
    else redirecting.value = true;
  } else if (action === "LAND" || action === "RETURN_HOME") {
    redirecting.value = false;
    confirming.value = action;
  }
}

function abort(): void {
  const id = mission.value?.id;
  const choice = confirming.value;
  confirming.value = null;
  if (id && choice) void missions.act(id, "abort", { action: choice });
}
</script>

<template>
  <section
    class="detail"
    aria-labelledby="mission-heading"
    data-testid="mission-detail"
  >
    <header class="head">
      <AppButton
        size="sm"
        variant="ghost"
        class="back"
        data-testid="mission-back"
        @click="missions.close()"
      >
        <template #icon>
          <AppIcon name="arrow-left" />
        </template>
        Dismiss details
      </AppButton>
      <h3 id="mission-heading">
        {{ title }}
      </h3>
      <IconButton
        v-if="mission && canWrite && !renaming"
        ref="renameButton"
        icon="edit"
        label="Rename"
        data-testid="mission-rename"
        @click="startRename"
      />
      <StatusChip
        v-if="mission"
        v-bind="missionChip(mission.state)"
        testid="mission-state"
      />
      <RowMenu
        v-if="mission && canRemove && !live"
        label="More actions for this mission"
        :items="menuItems"
        testid="mission-menu"
        @select="deleting = true"
      />
    </header>
    <p
      class="sr-only"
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
      <p
        v-if="outcome"
        class="outcome"
        data-testid="mission-outcome"
      >
        {{ outcome }}
        <RelTime
          v-if="mission.ended_at"
          :iso="mission.ended_at"
        />
      </p>
      <p
        v-if="mission.state === 'FAILED'"
        class="warn failed"
        data-testid="mission-failure-reason"
      >
        Failure reason: {{ mission.failure_reason ?? NO_DATA }}
      </p>
      <div
        v-if="missions.waiting.has(mission.id)"
        class="waiting"
      >
        <StatusChip
          state="WAITING"
          tone="accent"
          :text="`Launches when ${name} lands`"
          testid="mission-waiting"
        />
        <AppButton
          v-if="canWrite"
          size="sm"
          variant="ghost"
          aria-label="Cancel the launch"
          data-testid="mission-waiting-cancel"
          @click="missions.stopWaiting(mission.id)"
        >
          Cancel
        </AppButton>
      </div>
      <dl class="facts">
        <div>
          <dt>Drone</dt>
          <dd data-testid="mission-drone">
            {{ name }}
          </dd>
        </div>
        <div v-if="mission.progress_pct !== null">
          <dt>Progress</dt>
          <dd data-testid="mission-progress">
            {{ progressText(mission.progress_pct) }}
          </dd>
        </div>
        <div v-if="mission.waypoint_index !== null">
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
        v-if="actionError && !redirecting"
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
      <Disclosure
        v-model:open="stopsOpen"
        :label="'Stops'"
        :count="mission.waypoints.length"
        testid="mission-stops-disclosure"
      >
        <ol
          class="stops"
          aria-label="Stops"
          data-testid="mission-stops"
        >
          <li
            v-for="(point, index) in mission.waypoints"
            :key="index"
            :aria-current="mission.state === 'ACTIVE' && mission.waypoint_index === index ? 'step' : undefined"
          >
            {{ stopText(point, index) }}
          </li>
        </ol>
      </Disclosure>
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
              variant="ghost"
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
            v-if="missions.abortSent.has(mission.id) && !redirecting"
            class="muted"
            role="status"
            data-testid="mission-abort-sent"
          >
            Abort sent. Waiting for the drone.
          </p>
          <div class="buttons">
            <RowMenu
              label="Abort"
              text="Abort"
              variant="danger"
              :items="abortItems"
              :disabled="pending !== undefined"
              testid="mission-abort"
              @select="chooseAbort"
            />
          </div>
          <CommandForm
            v-if="redirecting"
            :key="mission.id"
            :drone-id="mission.drone_id"
            :live-state="drone?.state ?? null"
            :link-lost="linkLost"
            :abort-mission="mission"
            @cancel="redirecting = false"
          />
        </template>
      </template>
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
          <RelTime :iso="entry.ts" />
          <AppTooltip :text="`${entry.kind} · ${dataText(entry.data)}`">
            <template #default="{ id }">
              <span
                tabindex="0"
                :aria-describedby="id"
              >{{ eventText(entry) }}</span>
            </template>
          </AppTooltip>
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
      <strong>{{ name }}</strong> will stop the mission and {{ confirming ? ABORT_CHOICES[confirming].effect : "" }}.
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
      <template v-if="deleteCopy">
        <strong>{{ deleteCopy.target }}</strong> {{ deleteCopy.rest }}
      </template>
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.detail {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-width: 0;
}
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-1) var(--space-2);
}
.back {
  margin-left: calc(-1 * var(--space-2));
}
.rename {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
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
  padding: var(--space-1) var(--space-2);
  font: inherit;
  font-size: var(--text-sm);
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
  font-size: var(--text-lg);
  font-weight: 600;
}
h4 {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--muted);
}
.facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-2) var(--space-3);
  margin: 0;
}
dt {
  font-size: var(--text-xs);
  color: var(--muted);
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
  font-size: var(--text-sm);
}
.outcome {
  font-weight: 600;
}
.waiting {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
}
.stops {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  margin: 0;
  padding: 0;
  list-style: none;
  font-family: var(--font-mono);
  font-size: var(--text-xs);
}
.stops li[aria-current="step"] {
  color: var(--accent);
  font-weight: 600;
}
.muted {
  color: var(--muted);
  font-size: var(--text-xs);
}
.err {
  color: var(--crit);
  font-size: var(--text-xs);
}
.warn {
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--warn);
  border-radius: var(--radius-md);
  color: var(--warn);
  font-size: var(--text-xs);
  overflow-wrap: anywhere;
}
.failed {
  border-color: var(--crit);
  color: var(--crit);
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}
ol {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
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
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
