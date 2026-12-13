<script setup lang="ts">
import { computed } from "vue";
import type { components } from "@contracts/api/copilot-api.v1";
import { formatPlanned } from "../eta/display";
import { useCommandsStore } from "../stores/commands";
import { useFleetStore } from "../stores/fleet";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import { humanize } from "./format";
import StatusChip from "./StatusChip.vue";

const props = defineProps<{
  proposal: components["schemas"]["Proposal"];
  result?: components["schemas"]["ConfirmReply"];
  consumed: boolean;
  busy: boolean;
}>();
defineEmits<{ confirm: [] }>();
const commands = useCommandsStore();
const fleet = useFleetStore();

/** The action in words. An operation this client does not know yet (the contract adds them) reads humanized. */
const ACTIONS: Record<string, string> = {
  goto: "Go to",
  return_home: "Return home",
  land: "Land",
  create_mission: "Plan mission",
  create_and_start_mission: "Start mission",
  abort_return_home: "Abort and return home",
  takeoff: "Take off",
  set_speed: "Set speed",
  start_mission: "Launch mission",
};
const actionOf = (operation: string): string => ACTIONS[operation] ?? humanize(operation);
/** The drone's name once the registry answered, else the id without its namespace ("d001"). */
function droneOf(id: string): string {
  const name = fleet.drones.get(id)?.name;
  return name && name !== id ? name : id.split("-").slice(1).join("-") || id;
}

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
    <ol>
      <li
        v-for="({ step, outcome, commands: tracked }, index) in rows"
        :key="index"
        class="step"
        data-testid="chat-proposal-step"
      >
        <strong>{{ step.description }}</strong>
        <div class="meta">
          <span
            class="drone"
            data-testid="chat-proposal-drone"
          >{{ droneOf(step.drone_id) }}</span>
          <span aria-hidden="true">·</span>
          <span>{{ actionOf(step.operation) }}</span>
          <template v-if="step.eta_s !== undefined">
            <span aria-hidden="true">·</span>
            <span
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
              <template v-else>{{ formatPlanned(step.eta_s) }}</template>
            </span>
          </template>
        </div>
        <div
          v-if="outcome || result"
          class="result"
        >
          <StatusChip
            v-if="outcome?.status === 'accepted'"
            state="ACCEPTED"
            tone="ok"
            text="Accepted by Fleet"
            testid="chat-proposal-result"
          />
          <template v-else-if="outcome?.status === 'failed'">
            <StatusChip
              :state="outcome.uncertain ? 'UNCERTAIN' : 'FAILED'"
              tone="crit"
              :text="outcome.uncertain ? 'Dispatch uncertain' : 'Step failed'"
              testid="chat-proposal-result"
            />
            <span class="reason">{{ outcome.reason }}</span>
          </template>
          <StatusChip
            v-else
            state="SKIPPED"
            tone="neutral"
            text="Skipped"
            testid="chat-proposal-result"
          />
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
              <span v-if="row.status === 'NACKED' && row.nack_reason === 'INJECTED'"> · Demo fault rejected this command.</span>
              <span v-else-if="row.status === 'NACKED'"> · {{ row.nack_reason }} {{ row.nack_detail }}</span>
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
    <div
      v-if="!consumed"
      class="actions"
    >
      <AppButton
        variant="primary"
        size="sm"
        :disabled="busy"
        @click="$emit('confirm')"
      >
        Confirm
      </AppButton>
      <span
        v-if="proposal.warning"
        class="warning"
        role="note"
        data-testid="chat-proposal-warning"
      ><AppIcon name="alert" />Warning: {{ proposal.warning }}</span>
    </div>
  </section>
</template>

<style scoped>
.card {
  display: grid;
  gap: var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--panel-2);
}
p { margin: 0; white-space: pre-wrap; }
ol { display: grid; gap: var(--space-3); margin: 0; padding: 0; list-style: none; }
.step { display: grid; gap: var(--space-1); }
.meta { display: flex; flex-wrap: wrap; gap: var(--space-1) var(--space-2); color: var(--muted); font-size: var(--text-xs); }
.drone { font-family: var(--font-mono); }
.result { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); font-size: var(--text-xs); }
.reason { color: var(--ink); }
ul { margin: 0; color: var(--muted); font-size: var(--text-xs); padding-inline-start: var(--space-4); }
.command { font-family: var(--font-mono); font-size: var(--text-xs); }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.warning {
  display: inline-flex; align-items: center; gap: var(--space-1); padding: var(--space-1) var(--space-2);
  color: var(--warn); background: var(--tint-warn); border-radius: var(--radius-sm); font-size: var(--text-xs);
}
</style>
