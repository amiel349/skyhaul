<script setup lang="ts">
// The header's view of the caller's own simulation: one button "Simulation · Running · 5" with a state dot.
// Its menu holds the drone count, the idle expiry, New simulation and Stop (confirmed). Only for roles
// with sandbox:use (visitor and admin). The button explains when the server has no simulations.
import { computed, ref, useId } from "vue";
import type { SandboxState } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { useSandboxStore } from "../stores/sandbox";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import NewSimulationDialog from "./NewSimulationDialog.vue";
import type { Tone } from "./status";
import { useNow } from "./useNow";
import { usePopover } from "./usePopover";

defineProps<{ replayAvailable?: boolean }>();
const emit = defineEmits<{ replay: [] }>();

const auth = useAuthStore();
const sandbox = useSandboxStore();
const now = useNow();

const visible = computed(() => auth.can("sandbox:use"));
const unavailableLabel = computed(() => sandbox.ready ? "Unavailable" : "Checking…");
const canRetry = computed(() => !sandbox.available && sandbox.problem?.during === "load");

const LOOK: Record<SandboxState, { text: string; tone: Tone }> = {
  STARTING: { text: "Starting", tone: "neutral" },
  RUNNING: { text: "Running", tone: "ok" },
  STOPPING: { text: "Stopping", tone: "warn" },
  STOPPED: { text: "Stopped", tone: "neutral" },
  FAILED: { text: "Failed", tone: "crit" },
};
const state = computed<SandboxState | null>(() =>
  sandbox.starting ? "STARTING" : (sandbox.sandbox?.state ?? null),
);
const look = computed(() => (state.value ? LOOK[state.value] : { text: "None", tone: "neutral" as Tone }));
const droneCount = computed(() => (state.value === "RUNNING" ? (sandbox.sandbox?.drone_count ?? null) : null));
const busy = computed(() => sandbox.changing !== null);
/** The server refuses a new run while one is starting or stopping (409). */
const canStop = computed(() => !sandbox.starting && sandbox.joinable);
const buttonName = computed(
  () => `Simulation · ${look.value.text}${droneCount.value === null ? "" : ` · ${droneCount.value}`}`,
);

/** The idle stop, as time left (the server's clock): only while the run is going. */
const idleText = computed(() => {
  const at = sandbox.sandbox?.idle_expires_at;
  if (state.value !== "RUNNING" || !at) return "";
  const left = Date.parse(at) - now.value;
  if (left <= 0) return "Stops for inactivity at any moment";
  return `Stops for inactivity in ${Math.ceil(left / 60_000)} min`;
});

const creating = ref(false);
const confirmingStop = ref(false);
const stopError = ref("");
const root = ref<HTMLElement | null>(null);
const button = ref<InstanceType<typeof AppButton> | null>(null);
const popover = usePopover(root, () => button.value?.$el.focus());
const panelId = useId();

// The fleet page's empty state opens the same dialog as the menu's New simulation.
defineExpose({
  openNew: (): void => { if (sandbox.available && !busy.value) creating.value = true; },
  focusTrigger: (): void => button.value?.$el.focus(),
});

function closeCreate(): void {
  creating.value = false;
  popover.close(true);
}

function askToStop(): void {
  stopError.value = "";
  confirmingStop.value = true;
}

async function stop(): Promise<void> {
  const result = await sandbox.stop();
  if (!result.ok) {
    stopError.value = result.message;
    return;
  }
  confirmingStop.value = false;
  popover.close(true);
}
</script>

<template>
  <div
    v-if="visible"
    ref="root"
    class="sim"
    role="group"
    aria-label="Your simulation"
    data-testid="sandbox-chip"
    v-on="popover.handlers"
  >
    <AppButton
      v-if="canRetry"
      class="trigger"
      aria-label="Retry checking simulation availability"
      data-testid="sandbox-menu-button"
      @click="void sandbox.retry()"
    >
      Retry simulation
    </AppButton>
    <AppButton
      v-else
      ref="button"
      class="trigger"
      :aria-label="sandbox.available ? buttonName : 'Simulation'"
      :disabled="!sandbox.available"
      :reason="sandbox.unavailableReason"
      :aria-expanded="popover.open.value"
      :aria-controls="popover.open.value ? panelId : undefined"
      data-testid="sandbox-menu-button"
      @click="popover.toggle()"
    >
      <template #icon>
        <span
          v-if="busy"
          class="spin"
          data-testid="sandbox-spinner"
        />
        <span
          v-else
          class="dot"
          :data-tone="look.tone"
        />
      </template>
      <span class="label"><span class="word hide-narrow">Simulation · </span><span
        class="state"
        :data-state="state ?? 'NONE'"
        :data-tone="look.tone"
        data-testid="sandbox-state"
      ><span class="hide-narrow">{{ sandbox.available ? look.text : unavailableLabel }}</span></span><span
        v-if="droneCount !== null"
        class="count"
      ><span class="hide-narrow"> · </span><span data-testid="sandbox-drone-count">{{ droneCount }}</span></span></span>
      <AppIcon name="chevron" />
    </AppButton>
    <span
      class="sr"
      role="status"
    >{{ sandbox.available ? look.text : unavailableLabel }}</span>
    <div
      v-if="popover.open.value"
      :id="panelId"
      class="panel"
      role="group"
      aria-label="Simulation"
      data-testid="sandbox-menu"
    >
      <p
        v-if="droneCount !== null"
        class="row"
        data-testid="sandbox-menu-drones"
      >
        {{ droneCount }} {{ droneCount === 1 ? "drone" : "drones" }}
      </p>
      <p
        v-else
        class="row muted"
      >
        {{ state === null ? "No simulation yet" : look.text }}
      </p>
      <p
        v-if="idleText"
        class="row muted"
        data-testid="sandbox-idle"
      >
        {{ idleText }}
      </p>
      <div class="actions">
        <AppButton
          v-if="replayAvailable && state === 'RUNNING'"
          size="sm"
          @click="popover.close(); emit('replay')"
        >
          Replay checklist
        </AppButton>
        <AppButton
          size="sm"
          :disabled="busy"
          reason="Wait until the simulation has finished starting or stopping"
          data-testid="sandbox-new"
          @click="creating = true"
        >
          New simulation
        </AppButton>
        <AppButton
          v-if="canStop"
          size="sm"
          variant="danger"
          data-testid="sandbox-stop"
          @click="askToStop"
        >
          Stop
        </AppButton>
      </div>
    </div>
    <NewSimulationDialog
      :open="creating"
      @close="closeCreate"
    />
    <ConfirmDialog
      :open="confirmingStop"
      title="Stop the simulation?"
      confirm-label="Stop simulation"
      :busy="sandbox.stopping"
      testid="sandbox-stop-dialog"
      @confirm="void stop()"
      @cancel="confirmingStop = false"
    >
      <p>Its drones, missions, alerts and commands are removed.</p>
      <p
        v-if="stopError"
        class="err"
        role="alert"
        data-testid="sandbox-stop-error"
      >
        {{ stopError }}
      </p>
    </ConfirmDialog>
  </div>
</template>

<style scoped>
.sim {
  position: relative;
}
.dot {
  display: block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--muted);
}
.dot[data-tone="ok"] {
  background: var(--ok);
}
.dot[data-tone="warn"] {
  background: var(--warn);
}
.dot[data-tone="crit"] {
  background: var(--crit);
}
.spin {
  display: block;
  width: 10px;
  height: 10px;
  border: 2px solid currentColor;
  border-right-color: transparent;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .spin {
    animation: none;
  }
}
.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
.count {
  font-family: var(--font-mono);
}
.panel {
  position: absolute;
  right: 0;
  top: calc(100% + var(--space-2));
  z-index: 2000;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  min-width: 240px;
  padding: var(--space-3);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
.row {
  margin: 0;
  font-size: var(--text-sm);
}
.muted {
  color: var(--muted);
}
.actions {
  display: flex;
  justify-content: space-between;
  gap: var(--space-2);
  padding-top: var(--space-1);
}
.err {
  color: var(--crit);
}
@media (max-width: 999px) {
  .hide-narrow {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
}
</style>
