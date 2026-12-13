<script setup lang="ts">
import { computed } from "vue";
import type { components } from "@contracts/api/copilot-api.v1";
import { commandLabel, COMMAND_STATUS_LABEL, rejectionReason } from "../commands/outcome";
import { formatPlanned } from "../eta/display";
import { useCommandsStore } from "../stores/commands";
import { useFleetStore } from "../stores/fleet";
import AppButton from "./AppButton.vue";
import Disclosure from "./Disclosure.vue";
import AppIcon from "./AppIcon.vue";
import { humanize } from "./format";
import StatusChip from "./StatusChip.vue";

const props = defineProps<{
  proposal: components["schemas"]["Proposal"];
  result?: components["schemas"]["ConfirmReply"];
  consumed: boolean;
  busy: boolean;
  cancelled?: boolean;
  failed?: boolean;
}>();
defineEmits<{ confirm: []; cancel: [] }>();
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

const redirect = computed(() => {
  const [first, second] = props.proposal.steps;
  return props.proposal.steps.length === 2 && first?.operation === "abort_return_home"
    && second?.operation === "goto" && first.drone_id === second.drone_id;
});
const confirmLabel = computed(() => {
  if (redirect.value) return "Confirm ending the patrol and redirecting";
  if (props.proposal.steps.length === 1) return `Confirm ${actionOf(props.proposal.steps[0]!.operation).toLowerCase()}`;
  return `Confirm ${props.proposal.steps.length} steps`;
});
const intro = computed(() => props.proposal.text.replace(/(?:^|\n)Review and confirm the proposed steps\.$/, "").trim());
const oneAircraft = computed(() => new Set(props.proposal.steps.map((step) => step.drone_id)).size === 1);
const heading = computed(() => {
  if (props.cancelled) return "Proposal cancelled";
  if (props.result?.failed) return props.result.accepted.length ? "Some steps accepted" : "Proposal interrupted";
  if (props.result) {
    const needsAttention = rows.value.some(({ commands: tracked }) => tracked.some(
      ({ row }) => row?.status === "NACKED" || row?.status === "FAILED" || row?.status === "TIMED_OUT",
    ));
    return needsAttention ? "Command needs attention" : "Requests accepted";
  }
  if (props.consumed) return props.failed ? "Confirmation ended" : "Confirming proposal…";
  return redirect.value ? "Redirect aircraft" : "Review proposed flight actions";
});

type Tracked = { row?: ReturnType<typeof commands.forDrone>[number] };
function progressOf(tracked: Tracked[]): string {
  const statuses = tracked.map(({ row }) => row?.status);
  if (statuses.includes("NACKED")) return "Drone rejected a command. Check command details.";
  if (statuses.includes("TIMED_OUT")) return "A command has no response. Check the aircraft.";
  if (statuses.includes("FAILED")) return "A command was not sent. Check command details.";
  return statuses.every((status) => status === "ACKED") ? "Drone accepted the commands." : "Waiting for the drone’s replies.";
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
    <h3>{{ heading }}</h3>
    <p v-if="!consumed && intro">
      {{ intro }}
    </p>
    <p
      v-if="oneAircraft && proposal.steps.length"
      class="drone"
      data-testid="chat-proposal-drone"
    >
      {{ droneOf(proposal.steps[0]!.drone_id) }}
    </p>
    <p
      v-if="!consumed && proposal.warning"
      class="warning"
      role="note"
      data-testid="chat-proposal-warning"
    >
      <AppIcon name="alert" />{{ proposal.warning }}
    </p>
    <ol v-if="!cancelled">
      <li
        v-for="({ step, outcome, commands: tracked }, index) in rows"
        :key="index"
        class="step"
        data-testid="chat-proposal-step"
      >
        <strong><span class="step-number">{{ index + 1 }}.</span> {{ step.description }}</strong>
        <div
          v-if="!oneAircraft || step.eta_s !== undefined"
          class="meta"
        >
          <span
            v-if="!oneAircraft"
            class="drone"
            data-testid="chat-proposal-drone"
          >{{ droneOf(step.drone_id) }}</span>
          <template v-if="step.eta_s !== undefined">
            <span
              v-if="!oneAircraft"
              aria-hidden="true"
            >·</span>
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
            text="Request accepted by Fleet"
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
        <p
          v-if="outcome?.status === 'accepted' && tracked.length"
          class="note"
        >
          {{ progressOf(tracked) }}
        </p>
        <Disclosure
          v-if="tracked.length"
          label="Command details"
        >
          <ul aria-label="Command updates">
            <li
              v-for="{ id, row } in tracked"
              :key="id"
            >
              <template v-if="row">
                <span>{{ commandLabel(row.type) }} · {{ COMMAND_STATUS_LABEL[row.status] }}</span>
                <span class="command"> · {{ row.type }} · {{ row.status }}</span>
                <span v-if="row.status === 'NACKED' && row.nack_reason === 'INJECTED'"> · Demo fault rejected this command.</span>
                <span v-else-if="row.status === 'NACKED'"> · {{ rejectionReason(row.nack_reason) }} {{ row.nack_detail }}</span>
              </template>
              <template v-else>
                Awaiting drone reply · {{ id }}
              </template>
            </li>
          </ul>
        </Disclosure>
      </li>
    </ol>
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
        {{ confirmLabel }}
      </AppButton>
      <AppButton
        variant="ghost"
        size="sm"
        :disabled="busy"
        @click="$emit('cancel')"
      >
        Cancel proposal
      </AppButton>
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
h3 { margin: 0; font-size: var(--text-md); }
p { margin: 0; white-space: pre-wrap; }
ol { display: grid; gap: var(--space-3); margin: 0; padding: 0; list-style: none; }
.step-number, .note { color: var(--muted); }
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
