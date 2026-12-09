<script setup lang="ts">
// "Break something" on a drone of the caller's own running simulation: three fixed faults (ADR 0019).
// Nothing else on the page changes here; the effect arrives as telemetry, alerts and NACKs.
import { computed, ref, watch } from "vue";
import type { SandboxFaultAction } from "../api/types";
import { useAuthStore } from "../stores/auth";
import { useSandboxStore, type FaultResult } from "../stores/sandbox";
import AppButton from "./AppButton.vue";

const props = defineProps<{ droneId: string }>();

const auth = useAuthStore();
const sandbox = useSandboxStore();

const visible = computed(
  () =>
    auth.can("sandbox:use") &&
    sandbox.sandbox?.state === "RUNNING" &&
    sandbox.sandbox.drone_ids.includes(props.droneId),
);

const pending = ref<SandboxFaultAction | null>(null);
const result = ref<FaultResult | null>(null);

watch(
  () => props.droneId,
  () => (result.value = null),
);

async function inject(action: SandboxFaultAction): Promise<void> {
  if (pending.value) return;
  const droneId = props.droneId;
  pending.value = action;
  result.value = null;
  const answer = await sandbox.injectFault(droneId, action);
  pending.value = null;
  // Another drone is open by now: the answer is not about it.
  if (droneId === props.droneId) result.value = answer;
}
</script>

<template>
  <section
    v-if="visible"
    class="break"
    aria-labelledby="break-heading"
    data-testid="break-something"
  >
    <h3 id="break-heading">
      Break something
    </h3>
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
        aria-describedby="fault-drain-warning"
        data-testid="fault-battery-drain"
        @click="void inject('BATTERY_DRAIN')"
      >
        Drain battery
      </AppButton>
    </div>
    <p
      id="fault-drain-warning"
      class="warn"
      data-testid="fault-drain-warning"
    >
      Warning: after a battery drain the drone may not recover. New simulation gives you fresh drones.
    </p>
    <!-- Always there, so a screen reader hears the text that appears in it. -->
    <p
      class="done"
      role="status"
      data-testid="fault-status"
    >
      {{ result?.ok ? result.message : "" }}
    </p>
    <p
      v-if="result && !result.ok"
      class="err"
      role="alert"
      data-testid="fault-error"
    >
      {{ result.message }}
    </p>
  </section>
</template>

<style scoped>
.break {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
h3 {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--muted);
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
p {
  margin: 0;
  font-size: var(--text-xs);
}
.warn {
  color: var(--warn);
}
.done:empty {
  /* Takes no room until it says something, and stays in the accessibility tree. */
  margin-top: -8px;
}
.err {
  color: var(--crit);
}
</style>
