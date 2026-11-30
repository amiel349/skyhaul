<script setup lang="ts">
// One mission: state, progress, the drone's link, the actions its state allows, its history and,
// while this is shown, its route on the map.
import { computed, onBeforeUnmount, ref, watch } from "vue";
import type { MissionAbortAction } from "../api/types";
import { missionBlockedReason } from "../commands/availability";
import { useAuthStore } from "../stores/auth";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { isFinal, useMissionsStore } from "../stores/missions";
import AppButton from "./AppButton.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import { formatTimestamp, NO_DATA } from "./format";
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
const mapPick = useMapPickStore();
const missions = useMissionsStore();

const mission = computed(() => (missions.openId ? missions.byId.get(missions.openId) : undefined));
const drone = computed(() => (mission.value ? fleet.drones.get(mission.value.drone_id) : undefined));
const name = computed(() => drone.value?.name ?? mission.value?.drone_id ?? "");
const link = computed(() => (drone.value ? linkChip(drone.value) : { text: "NO DATA", tone: "neutral" as const }));
const linkLost = computed(() => drone.value?.state?.link === "LOST");
const history = computed(() => (missions.openId ? (missions.events.get(missions.openId) ?? []) : []));
const pending = computed(() => (missions.openId ? missions.pending.get(missions.openId) : undefined));
const actionError = computed(() => (missions.openId ? missions.actionError.get(missions.openId) : undefined));
const canWrite = computed(() => auth.can("mission:write"));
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
    <h3 id="mission-heading">
      Mission of {{ name || "..." }}
    </h3>
    <p
      v-if="!mission"
      class="muted"
      :role="missions.openError ? 'alert' : 'status'"
    >
      {{ missions.openError ?? "Loading..." }}
    </p>
    <template v-else>
      <dl class="facts">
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
        v-if="actionError"
        class="err"
        role="alert"
        data-testid="mission-action-error"
      >
        {{ actionError }}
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
              :disabled="pending !== undefined || blocked !== null"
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
h3,
h4 {
  margin: 0;
  overflow-wrap: anywhere;
}
h3 {
  font-size: 14px;
}
h4 {
  font-size: 11px;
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
  font-size: 11px;
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
dd {
  margin: 0;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
progress {
  width: 100%;
  accent-color: var(--accent);
}
p {
  margin: 0;
  font-size: 12px;
}
.muted {
  color: var(--muted);
}
.err {
  color: var(--crit);
}
.warn {
  padding: 8px 10px;
  border: 1px solid var(--warn);
  border-radius: 6px;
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
  font-size: 13px;
}
li {
  display: flex;
  flex-direction: column;
  overflow-wrap: anywhere;
}
time {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--muted);
}
</style>
