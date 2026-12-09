<script setup lang="ts">
import { computed } from "vue";
import type { components } from "@contracts/api/copilot-api.v1";
import { formatPlanned } from "../eta/display";
import { useCommandsStore } from "../stores/commands";
import AppButton from "./AppButton.vue";

const props = defineProps<{
  proposal: components["schemas"]["Proposal"];
  result?: components["schemas"]["ConfirmReply"];
  consumed: boolean;
  busy: boolean;
}>();
defineEmits<{ confirm: [] }>();
const commands = useCommandsStore();

const rows = computed(() => props.proposal.steps.map((step, index) => {
  const result = props.result;
  const outcome = result?.accepted[index] ?? (index === result?.accepted.length ? result.failed : undefined);
  return {
    step,
    outcome,
    commands: (outcome?.command_ids ?? []).map(id => ({
      id,
      row: commands.forDrone(step.drone_id).find(command => command.id === id),
    })),
  };
}));
</script>

<template>
  <section
    class="card"
    aria-label="Proposed steps"
  >
    <p>{{ proposal.text }}</p>
    <p
      v-if="proposal.warning"
      class="warning"
      role="note"
      data-testid="chat-proposal-warning"
    >
      Warning: {{ proposal.warning }}
    </p>
    <ol>
      <li
        v-for="({ step, outcome, commands: tracked }, index) in rows"
        :key="index"
      >
        <strong>{{ step.description }}</strong>
        <div
          v-if="step.eta_s !== undefined"
          class="eta"
          data-testid="chat-proposal-eta"
        >
          <template v-if="step.stop_eta_s?.length">
            <span
              v-for="(stop, stopIndex) in step.stop_eta_s"
              :key="stopIndex"
            >Stop {{ stopIndex + 1 }}: {{ formatPlanned(stop).toLowerCase() }}. </span>
            <span>Total: {{ formatPlanned(step.eta_s).toLowerCase() }}</span>
          </template>
          <template v-else>
            {{ formatPlanned(step.eta_s) }}
          </template>
        </div>
        <div v-if="outcome?.status === 'accepted'">
          Accepted by Fleet
        </div>
        <div
          v-else-if="outcome?.status === 'failed'"
          class="failure"
        >
          {{ outcome.uncertain ? "Dispatch uncertain" : "Step failed" }} · {{ outcome.reason }}
        </div>
        <div v-else-if="result">
          Skipped
        </div>
        <ul
          v-if="tracked.length"
          aria-label="Command updates"
        >
          <li
            v-for="{ id, row } in tracked"
            :key="id"
          >
            <template v-if="row">
              <span class="command">{{ row.type }} · {{ row.status }}</span>
              <span v-if="row.status === 'NACKED'"> · {{ row.nack_reason }} {{ row.nack_detail }}</span>
            </template>
            <template v-else>
              Awaiting drone reply · {{ id }}
            </template>
          </li>
        </ul>
      </li>
    </ol>
    <p v-if="result">
      {{ result.text }}
    </p>
    <AppButton
      v-if="!consumed"
      variant="primary"
      :disabled="busy"
      @click="$emit('confirm')"
    >
      Confirm
    </AppButton>
  </section>
</template>

<style scoped>
.card {
  padding: 12px;
  border: 1px solid var(--line);
  border-inline-start: 3px solid var(--accent);
  border-radius: var(--radius-md);
  background: var(--panel-2);
}
p { margin: 0; white-space: pre-wrap; }
ol { margin: 10px 0; padding-inline-start: 22px; }
ol > li { padding: 3px 0; }
ul { color: var(--muted); padding-inline-start: 16px; }
.command { font-family: var(--font-mono); font-size: var(--text-xs); }
.failure { color: var(--warn); }
.eta { color: var(--muted); font-size: var(--text-xs); }
.warning { margin-top: 8px; color: var(--warn); font-weight: 500; }
</style>
