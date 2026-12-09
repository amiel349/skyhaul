<script setup lang="ts">
// The top bar's view of the caller's own simulation, with New simulation and Stop. Only for roles with
// sandbox:use (visitor and admin), and only when the server has sandboxes on.
import { computed, nextTick, ref } from "vue";
import type { SandboxState } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { useSandboxStore } from "../stores/sandbox";
import AppButton from "./AppButton.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import NewSimulationDialog from "./NewSimulationDialog.vue";
import StatusChip from "./StatusChip.vue";
import type { Tone } from "./status";

const auth = useAuthStore();
const sandbox = useSandboxStore();

const visible = computed(() => auth.can("sandbox:use") && sandbox.available);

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
const drones = computed(() => {
  const current = sandbox.sandbox;
  if (state.value !== "RUNNING" || !current) return "";
  return `${current.drone_count} ${current.drone_count === 1 ? "drone" : "drones"}`;
});
/** The server refuses a new run while one is starting or stopping (409). */
const changing = computed(() => state.value === "STARTING" || state.value === "STOPPING");
const canStop = computed(() => !sandbox.starting && sandbox.joinable);

const creating = ref(false);
const confirmingStop = ref(false);
const stopError = ref("");
const root = ref<HTMLElement | null>(null);

/** The button that opened a dialog may be gone or not the last focus: park it on "New simulation". */
async function focusNew(): Promise<void> {
  await nextTick();
  if (document.activeElement === null || document.activeElement === document.body) {
    root.value?.querySelector("button")?.focus();
  }
}

function closeCreate(): void {
  creating.value = false;
  void focusNew();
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
  await focusNew();
}
</script>

<template>
  <div
    v-if="visible"
    ref="root"
    class="chip"
    role="group"
    aria-label="Your simulation"
    data-testid="sandbox-chip"
  >
    <span class="title">Simulation</span>
    <span
      class="state"
      role="status"
    >
      <StatusChip
        :state="state ?? 'NONE'"
        :text="look.text"
        :tone="look.tone"
        testid="sandbox-state"
      />
      <span
        v-if="drones"
        class="count"
        data-testid="sandbox-drone-count"
      >{{ drones }}</span>
    </span>
    <AppButton
      size="sm"
      :disabled="changing"
      :title="changing ? 'Wait until the simulation has finished starting or stopping' : undefined"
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
.chip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 3px 6px 3px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.title {
  font-size: var(--text-xs);
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.state {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.count {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
}
.err {
  color: var(--crit);
}
</style>
