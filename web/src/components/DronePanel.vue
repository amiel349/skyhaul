<script setup lang="ts">
// The inspector: the drone's name and its four or five facts that matter (state, battery and minutes left, speed,
// altitude, target and the time to it), everything else under Details, then the command form and the compact log.
import { computed, watch } from "vue";
import { useRouter } from "vue-router";
import { automatically } from "../api/client";
import { DELAYED } from "../eta/display";
import { useAuthStore } from "../stores/auth";
import { useEtaStore } from "../stores/eta";
import { useFleetStore } from "../stores/fleet";
import { useMissionsStore } from "../stores/missions";
import { useSelectionStore } from "../stores/selection";
import AppButton from "./AppButton.vue";
import BatteryBar from "./BatteryBar.vue";
import BreakSomething from "./BreakSomething.vue";
import CommandForm from "./CommandForm.vue";
import CommandList from "./CommandList.vue";
import Disclosure from "./Disclosure.vue";
import EmptyState from "./EmptyState.vue";
import { formatPoint, NO_DATA } from "./format";
import IconButton from "./IconButton.vue";
import RelTime from "./RelTime.vue";
import StatusChip from "./StatusChip.vue";

const auth = useAuthStore();
const fleet = useFleetStore();
const etaStore = useEtaStore();
const missions = useMissionsStore();
const selection = useSelectionStore();
const router = useRouter();
const drone = computed(() => (selection.selectedId ? fleet.drones.get(selection.selectedId) : undefined));
const state = computed(() => drone.value?.state ?? null);
// Recomputed with every telemetry message; the store keeps the text steady between refreshes.
const eta = computed(() => (drone.value ? etaStore.forDrone(drone.value.id) : null));
const position = computed(() => state.value?.position ?? null);
// Without command:send there is no command UI at all.
const canCommand = computed(() => auth.can("command:send"));
const stale = computed(() => state.value?.link === "LOST");
const armed = computed(() => (state.value?.armed == null ? NO_DATA : state.value.armed ? "Yes" : "No"));

/** Minutes of flight left, in words: "about 12 min left". */
const remaining = computed(() => {
  const seconds = state.value?.est_remaining_s;
  if (seconds == null) return "";
  return seconds < 60 ? "under 1 min left" : `about ${Math.round(seconds / 60)} min left`;
});
const oneDecimal = (value: number): number => Math.round(value * 10) / 10;

// The mission by its title, never by its UUID. The live ones are read when the drone has one we do not hold yet.
const missionId = computed(() => state.value?.mission_id ?? null);
watch(
  [() => drone.value?.id, missionId],
  ([droneId, id], [before]) => {
    if (id && !missions.byId.has(id)) void automatically(() => missions.fetchOne(id));
    else if (!id && droneId && droneId !== before) void automatically(() => missions.loadLive(droneId));
  },
  { immediate: true },
);
const mission = computed(() => {
  if (!missionId.value) return NO_DATA;
  const known = missions.byId.get(missionId.value);
  return known ? missions.titleOf(known) : `Mission ${missionId.value.slice(0, 8)}`;
});

function backToFleet(): void {
  selection.select(null);
  void router.push({ name: "fleet" });
}
</script>

<template>
  <section
    class="panel"
    aria-label="Drone"
    data-testid="drone-panel"
  >
    <EmptyState
      v-if="!drone && selection.notFoundId"
      icon="alert"
      text="Drone not found"
      role="alert"
      testid="drone-not-found"
    >
      <AppButton
        size="sm"
        data-testid="drone-back"
        @click="backToFleet"
      >
        Back to fleet
      </AppButton>
    </EmptyState>
    <EmptyState
      v-else-if="!drone && selection.notice"
      icon="alert"
      :text="selection.notice"
      role="alert"
      testid="drone-panel-notice"
    >
      <AppButton
        size="sm"
        data-testid="drone-back"
        @click="backToFleet"
      >
        Back to fleet
      </AppButton>
    </EmptyState>
    <EmptyState
      v-else-if="!drone"
      icon="crosshair"
      text="Select a drone on the map or in the list"
      testid="drone-panel-empty"
    />
    <div
      v-else
      class="detail"
    >
      <div class="head">
        <strong
          class="name"
          :title="drone.id"
          data-testid="drone-panel-name"
        >{{ drone.name }}</strong>
        <IconButton
          icon="crosshair"
          label="Follow on map"
          :aria-pressed="selection.follow ? 'true' : 'false'"
          data-testid="drone-panel-follow"
          @click="selection.setFollow(!selection.follow)"
        />
      </div>
      <p
        v-if="stale"
        class="banner"
        role="status"
        data-testid="drone-panel-stale"
      >
        Link lost
        <RelTime
          :iso="state?.last_seen_at"
          testid="drone-panel-last-seen"
        />
        · values are the last received
      </p>
      <p
        v-if="!state"
        class="muted"
        data-testid="drone-panel-waiting"
      >
        Waiting for telemetry
      </p>
      <dl
        v-else
        class="facts"
        :class="{ stale }"
        :data-stale="stale"
        data-testid="drone-panel-facts"
      >
        <div>
          <dt>State</dt>
          <dd>
            <StatusChip
              v-if="state.flight_state"
              :state="state.flight_state"
              :tone="state.flight_state === 'LANDED' || state.flight_state === 'ARMED' ? 'neutral' : 'accent'"
              testid="drone-panel-flight-state"
            />
            <span
              v-else
              data-state="NO_DATA"
              data-testid="drone-panel-flight-state"
            >{{ NO_DATA }}</span>
          </dd>
        </div>
        <div>
          <dt>{{ stale ? "Last known battery" : "Battery" }}</dt>
          <dd class="battery">
            <BatteryBar
              :pct="state.battery_pct"
              testid="drone-panel-battery"
            />
            <span
              v-if="remaining && !stale"
              class="muted"
              data-testid="drone-panel-remaining"
            >{{ remaining }}</span>
          </dd>
        </div>
        <div>
          <dt>Speed</dt>
          <dd
            class="mono"
            data-testid="drone-panel-speed"
          >
            {{ position ? `${oneDecimal(position.ground_speed_mps)} m/s` : NO_DATA }}
          </dd>
        </div>
        <div>
          <dt>Altitude</dt>
          <dd
            class="mono"
            data-testid="drone-panel-altitude"
          >
            {{ position ? `${Math.round(position.altitude_m)} m` : NO_DATA }}
          </dd>
        </div>
        <div v-if="state.target">
          <dt>Target</dt>
          <dd
            class="mono"
            data-testid="drone-panel-target"
          >
            {{ formatPoint(state.target) }}
          </dd>
        </div>
        <div v-if="eta">
          <dt>Time to target</dt>
          <dd data-testid="drone-panel-eta">
            <StatusChip
              v-if="eta === DELAYED"
              state="DELAYED"
              tone="warn"
              text="Delayed"
            />
            <template v-else>
              {{ eta }}
            </template>
          </dd>
        </div>
      </dl>
      <Disclosure
        label="Details"
        testid="drone-details"
      >
        <dl class="facts details">
          <div>
            <dt>Armed</dt>
            <dd data-testid="drone-panel-armed">
              {{ armed }}
            </dd>
          </div>
          <div>
            <dt>Heading</dt>
            <dd
              class="mono"
              data-testid="drone-panel-heading"
            >
              {{ position ? `${Math.round(position.heading_deg) % 360}°` : NO_DATA }}
            </dd>
          </div>
          <div class="wide">
            <dt>Position</dt>
            <dd
              class="mono"
              data-testid="drone-panel-position"
            >
              {{ formatPoint(position) }}
            </dd>
          </div>
          <div>
            <dt>Last heartbeat</dt>
            <dd data-testid="drone-panel-heartbeat-cell">
              <RelTime
                :iso="state?.last_heartbeat_at"
                testid="drone-panel-heartbeat"
              />
            </dd>
          </div>
          <div>
            <dt>Mission</dt>
            <dd data-testid="drone-panel-mission">
              {{ mission }}
            </dd>
          </div>
          <div class="wide">
            <dt>ID</dt>
            <dd
              class="mono"
              data-testid="drone-panel-id"
            >
              {{ drone.id }}
            </dd>
          </div>
        </dl>
      </Disclosure>
      <div
        v-if="canCommand"
        data-testid="drone-panel-commands"
      >
        <CommandForm
          :drone-id="drone.id"
          :link-lost="stale"
          :live-state="state"
        />
      </div>
      <BreakSomething :drone-id="drone.id" />
      <section
        v-if="canCommand"
        class="log"
        aria-labelledby="log-heading"
        data-testid="command-log"
      >
        <h3 id="log-heading">
          Command log
        </h3>
        <CommandList :drone-id="drone.id" />
      </section>
    </div>
  </section>
</template>

<style scoped>
.panel {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  min-width: 0;
}
.muted {
  color: var(--muted);
  margin: 0;
}
.detail {
  padding: var(--space-3);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}
.name {
  min-width: 0;
  font-size: var(--text-lg);
  font-weight: 600;
  overflow-wrap: anywhere;
}
/* One banner for a lost link; the facts under it go quiet instead of red. */
.banner {
  margin: 0;
  padding: var(--space-2) var(--space-3);
  font-size: var(--text-sm);
  color: var(--crit);
  background: var(--tint-crit);
  border: 1px dashed var(--crit);
  border-radius: var(--radius-md);
}
.facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-2) var(--space-3);
  margin: 0;
}
.facts div {
  min-width: 0;
}
.facts .wide {
  grid-column: 1 / -1;
}
dt {
  font-size: var(--text-xs);
  color: var(--muted);
}
dd {
  margin: 0;
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.battery {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.facts.stale dd {
  color: var(--muted);
}
.mono {
  font-family: var(--font-mono);
}
.log {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.log h3 {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 600;
}
</style>
