<script setup lang="ts">
// "Break something" on a drone of the caller's own running simulation: three fixed faults (ADR 0019).
// Nothing else on the page changes here; the effect arrives as telemetry, alerts and NACKs.
import { computed, ref, watch } from "vue";
import type { SandboxFaultAction } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { useSandboxStore, type FaultResult } from "../stores/sandbox";
import RelTime from "./RelTime.vue";
import AppButton from "./AppButton.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import Disclosure from "./Disclosure.vue";

const props = defineProps<{ droneId: string }>();

const auth = useAuthStore();
const sandbox = useSandboxStore();

const visible = computed(
  () =>
    auth.can("sandbox:use") &&
    sandbox.sandbox?.state === "RUNNING" &&
    sandbox.sandbox.drone_ids.includes(props.droneId),
);

const confirmingDrain = ref(false);
const pending = ref<SandboxFaultAction | null>(null);
const result = ref<FaultResult | null>(null);

// A response can arrive after switching away and back to the same aircraft.
let generation = 0;
watch(
  () => props.droneId,
  () => {
    generation++;
    confirmingDrain.value = false;
    pending.value = null;
    result.value = null;
  },
);

// Draining the battery can leave the drone unable to recover: that is said where it is confirmed, not all the time.
function askDrain(): void {
  confirmingDrain.value = true;
}
function confirmDrain(): void {
  confirmingDrain.value = false;
  void inject("BATTERY_DRAIN");
}

async function inject(action: SandboxFaultAction): Promise<void> {
  if (pending.value) return;
  const started = generation;
  pending.value = action;
  result.value = null;
  const answer = await sandbox.injectFault(props.droneId, action);
  if (started !== generation) return;
  pending.value = null;
  result.value = answer;
}
</script>

<template>
  <section
    v-if="visible"
    class="break"
    aria-label="Break something"
    data-testid="break-something"
  >
    <Disclosure
      label="Break something (demo)"
      testid="break-disclosure"
    >
      <div class="buttons">
        <AppButton
          size="sm"
          :loading="pending === 'LINK_LOSS_30S'"
          :disabled="pending !== null"
          data-testid="fault-link-loss"
          @click="void inject('LINK_LOSS_30S')"
        >
          Drop link for 30 s
        </AppButton>
        <AppButton
          size="sm"
          :loading="pending === 'NACK_NEXT'"
          :disabled="pending !== null"
          data-testid="fault-nack-next"
          @click="void inject('NACK_NEXT')"
        >
          Reject next command
        </AppButton>
        <AppButton
          size="sm"
          variant="danger"
          :loading="pending === 'BATTERY_DRAIN'"
          :disabled="pending !== null"
          data-testid="fault-battery-drain"
          @click="askDrain"
        >
          Drain battery
        </AppButton>
      </div>
    </Disclosure>
    <!-- Always there, so a screen reader hears the text that appears in it. -->
    <p
      class="done"
      :class="{ empty: !result?.ok }"
    >
      <span
        role="status"
        data-testid="fault-status"
      >{{ result?.ok ? result.message : "" }}</span>
      <RelTime
        v-if="result?.ok"
        :iso="result.receivedAt"
      />
    </p>
    <p
      v-if="result && !result.ok"
      class="err"
      role="alert"
      data-testid="fault-error"
    >
      {{ result.message }}
    </p>
    <ConfirmDialog
      :open="confirmingDrain"
      title="Drain the battery?"
      confirm-label="Drain battery"
      testid="fault-drain-dialog"
      @confirm="confirmDrain"
      @cancel="confirmingDrain = false"
    >
      <p data-testid="fault-drain-warning">
        After a battery drain the drone may not recover. New simulation gives you fresh drones.
      </p>
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.break {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}
p {
  margin: 0;
  font-size: var(--text-xs);
}
.done {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-1);
}
.done.empty {
  position: absolute;
}
.err {
  color: var(--crit);
}
</style>
