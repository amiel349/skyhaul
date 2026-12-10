<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, shallowRef, useId, watch } from "vue";
import type { Command, DirectCommandType, DroneLiveState } from "../api/types";
import { blockedReason } from "../commands/availability";
import { COMMAND_LABEL, commandOutcome } from "../commands/outcome";
import { COMMAND_TYPES, FIELDS, parsePoint, validatePayload, type FieldErrors, type FieldName } from "../commands/payload";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useMapPickStore } from "../stores/mapPick";
import AppButton from "./AppButton.vue";
import AppSelect from "./AppSelect.vue";
import Disclosure from "./Disclosure.vue";
import IconButton from "./IconButton.vue";
import SegmentedControl, { type SegmentOption } from "./SegmentedControl.vue";
import { usePopover } from "./usePopover";

const props = defineProps<{ droneId: string; linkLost: boolean; liveState: DroneLiveState | null }>();

const commands = useCommandsStore();
const connection = useConnectionStore();
const mapPick = useMapPickStore();
const type = ref<DirectCommandType>("ARM");
const values = reactive<Partial<Record<FieldName, string>>>({});
const fieldErrors = ref<FieldErrors>({});
const error = ref<string | null>(null);
const sending = ref(false);

const fields = computed(() => FIELDS[type.value]);

// What the drone is certain to refuse now (commands/availability.ts).
const reasons = computed(
  () =>
    new Map(
      COMMAND_TYPES.map((name) => [name, blockedReason(name, props.liveState, connection.status === "live")] as const),
    ),
);
// The three commands a dispatcher sends most. Every command stays under More commands.
const QUICK: SegmentOption<DirectCommandType>[] = [
  { value: "RETURN_HOME", label: "Return home", testid: "command-quick-return-home" },
  { value: "LAND", label: "Land", testid: "command-quick-land" },
  { value: "GOTO", label: "Go to…", testid: "command-quick-goto" },
];
const quickOptions = computed(() => QUICK.map((option) => ({ ...option, disabled: Boolean(reasons.value.get(option.value)) })));
const typeOptions = computed(() =>
  COMMAND_TYPES.map((name) => ({
    value: name,
    label: COMMAND_LABEL[name],
    disabled: Boolean(reasons.value.get(name)),
  })),
);
// The commands the drone would refuse now, by reason, in the ⓘ popover: not a permanent warning on every drone.
const unavailable = computed(() => {
  const byReason = new Map<string, string[]>();
  for (const [name, reason] of reasons.value) {
    if (reason) byReason.set(reason, [...(byReason.get(reason) ?? []), COMMAND_LABEL[name]]);
  }
  return [...byReason].map(([reason, names]) => ({ reason, names: names.join(", ") }));
});
const blocked = computed(() => reasons.value.get(type.value) ?? null);

const infoRoot = ref<HTMLElement | null>(null);
const infoButton = ref<InstanceType<typeof IconButton> | null>(null);
const info = usePopover(infoRoot, () => infoButton.value?.focus());
const infoId = useId();

// The answer to the command just sent shows right under the action, and follows it to its ACK, NACK or timeout.
const sent = shallowRef<Command | null>(null);
const outcome = computed(() => {
  if (!sent.value) return null;
  const row = commands.forDrone(props.droneId).find((command) => command.id === sent.value?.id) ?? sent.value;
  return commandOutcome(row, COMMAND_LABEL[row.type as DirectCommandType] ?? row.type);
});
watch(() => props.droneId, () => (sent.value = null));

// The form opens on a command the drone can take. That is chosen once per drone, as soon as its state
// is known, and never after: if the drone moves on, only Send is disabled, so Send never changes
// its meaning under the dispatcher. A command they picked themselves is left alone.
const stateKnown = computed(
  () => connection.status === "live" && props.liveState?.link !== "LOST" && Boolean(props.liveState?.flight_state),
);
let settled = false;
watch(
  () => props.droneId,
  () => {
    settled = false;
    type.value = "ARM";
  },
);
watch(
  [() => props.droneId, stateKnown],
  () => {
    if (settled || !stateKnown.value) return;
    settled = true;
    if (blocked.value) type.value = COMMAND_TYPES.find((name) => !reasons.value.get(name)) ?? type.value;
  },
  { immediate: true },
);

function pick(value: string): void {
  settled = true;
  type.value = value as DirectCommandType;
}

// A new type or another drone starts a fresh form.
watch([type, () => props.droneId], () => {
  for (const key of Object.keys(values)) delete values[key as FieldName];
  fieldErrors.value = {};
  error.value = null;
  mapPick.resetTarget(); // another command or drone: no pick mode and no target marker
});

// A click on the map fills the two fields (6 decimals); a longitude past 180 stays and fails the range check on send.
watch(
  () => mapPick.picked,
  (point) => {
    if (!point || type.value !== "GOTO") return;
    values.lat = point.lat.toFixed(6);
    values.lon = point.lon.toFixed(6);
    delete fieldErrors.value.lat;
    delete fieldErrors.value.lon;
    mapPick.setTarget(parsePoint(values));
  },
);

// The marker follows the typed numbers and is removed while they are not a valid point.
watch(
  () => [values.lat, values.lon],
  () => mapPick.setTarget(type.value === "GOTO" ? parsePoint(values) : null),
);

onBeforeUnmount(() => mapPick.resetTarget());

function show(message: string): void {
  error.value = message;
}

async function submit(): Promise<void> {
  if (sending.value || blocked.value) return;
  error.value = null;
  sent.value = null;
  const checked = validatePayload(type.value, values);
  if (!checked.ok) {
    fieldErrors.value = checked.errors;
    return;
  }
  fieldErrors.value = {};
  sending.value = true;
  try {
    const result = await commands.send(props.droneId, type.value, checked.payload);
    if (result.ok) {
      sent.value = result.command;
      mapPick.setTarget(null); // sent: the marker goes; after a failure it stays so the dispatcher can retry
      return;
    }
    if (result.kind === "validation") {
      const known: FieldErrors = {};
      const rest: string[] = [];
      for (const [path, messages] of Object.entries(result.fields ?? {})) {
        const name = path.replace(/^payload\./, "") as FieldName;
        if (fields.value.some((f) => f.name === name)) known[name] = messages.join(", ");
        else rest.push(`${path}: ${messages.join(", ")}`);
      }
      fieldErrors.value = known;
      show(rest.length > 0 ? `${result.message} (${rest.join("; ")})` : result.message);
    } else if (result.kind === "rate_limited") {
      show(result.retryAfterS ? `${result.message} ${result.retryAfterS} s` : result.message);
    } else show(result.message);
  } finally {
    sending.value = false;
  }
}
</script>

<template>
  <form
    class="form"
    novalidate
    aria-label="Send a command"
    data-testid="command-form"
    @submit.prevent="submit"
  >
    <div class="quick">
      <SegmentedControl
        :model-value="type"
        label="Quick actions"
        :options="quickOptions"
        @update:model-value="pick"
      />
      <span
        v-if="unavailable.length > 0"
        ref="infoRoot"
        class="info"
        v-on="info.handlers"
      >
        <IconButton
          ref="infoButton"
          icon="info"
          label="Unavailable commands"
          :tooltip="!info.open.value"
          :aria-expanded="info.open.value"
          :aria-controls="info.open.value ? infoId : undefined"
          data-testid="command-unavailable-toggle"
          @click="info.toggle()"
        />
        <div
          v-if="info.open.value"
          :id="infoId"
          class="pop"
          role="group"
          aria-label="Unavailable now"
          data-testid="command-unavailable"
        >
          <strong>Unavailable now</strong>
          <ul>
            <li
              v-for="group in unavailable"
              :key="group.reason"
            >
              {{ group.names }}: {{ group.reason }}.
            </li>
          </ul>
        </div>
      </span>
    </div>
    <Disclosure
      label="More commands"
      testid="command-more"
    >
      <AppSelect
        id="command-type"
        :model-value="type"
        label="Command"
        :options="typeOptions"
        data-testid="command-type"
        @update:model-value="pick($event)"
      />
    </Disclosure>
    <template
      v-for="spec in fields"
      :key="`${type}-${spec.name}`"
    >
      <div class="row">
        <label :for="`command-field-${spec.name}`">{{ spec.label }} ({{ spec.unit }})</label>
        <input
          :id="`command-field-${spec.name}`"
          v-model="values[spec.name]"
          type="text"
          inputmode="decimal"
          autocomplete="off"
          :required="spec.required"
          :aria-invalid="fieldErrors[spec.name] ? 'true' : 'false'"
          :aria-describedby="fieldErrors[spec.name] ? `command-field-error-${spec.name}` : undefined"
          :data-testid="`command-field-${spec.name}`"
        >
        <span
          v-if="fieldErrors[spec.name]"
          :id="`command-field-error-${spec.name}`"
          class="err"
          role="alert"
          :data-testid="`command-field-error-${spec.name}`"
        >{{ fieldErrors[spec.name] }}</span>
      </div>
      <div
        v-if="spec.name === 'lon'"
        class="row"
      >
        <AppButton
          size="sm"
          class="pick"
          :variant="mapPick.targeting ? 'primary' : 'secondary'"
          :aria-pressed="mapPick.targeting ? 'true' : 'false'"
          data-testid="command-pick-on-map"
          @click="mapPick.toggle()"
        >
          Pick on map
        </AppButton>
      </div>
    </template>
    <p
      v-if="error"
      class="err"
      role="alert"
      data-testid="command-error"
    >
      {{ error }}
    </p>
    <div class="act">
      <AppButton
        type="submit"
        variant="primary"
        :loading="sending"
        :disabled="blocked !== null"
        :reason="blocked ?? undefined"
        data-testid="command-send"
      >
        {{ sending ? "Sending..." : "Send" }}
      </AppButton>
      <span
        class="chosen"
        data-testid="command-chosen"
      >{{ COMMAND_LABEL[type] }}</span>
    </div>
    <p
      v-if="blocked"
      class="note warn"
      role="status"
      data-testid="command-blocked"
    >
      {{ COMMAND_LABEL[type] }} is unavailable: {{ blocked }}.
    </p>
    <p
      v-if="linkLost"
      class="note"
      role="status"
      data-testid="command-link-warning"
    >
      The drone may not receive this, but you can still send it.
    </p>
    <p
      v-if="outcome"
      class="note"
      :class="outcome.failed ? 'err' : 'ok'"
      :role="outcome.failed ? 'alert' : 'status'"
      data-testid="command-result"
    >
      {{ outcome.text }}
    </p>
  </form>
</template>

<style scoped>
.form {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}
.quick {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
}
.info {
  position: relative;
  display: inline-flex;
}
.pop {
  position: absolute;
  top: calc(100% + var(--space-1));
  right: 0;
  z-index: 30;
  width: 260px;
  max-width: calc(100vw - 32px);
  padding: var(--space-3);
  font-size: var(--text-xs);
  color: var(--ink);
  background: var(--panel);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
.pop ul {
  list-style: none;
  margin: var(--space-1) 0 0;
  padding: 0;
  color: var(--muted);
}
.row {
  display: grid;
  gap: var(--space-1);
}
label {
  font-size: var(--text-xs);
  color: var(--muted);
}
input {
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  padding: var(--space-1) var(--space-2);
  min-height: 32px;
  font: inherit;
  font-size: var(--text-sm);
  min-width: 0;
}
input:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
input[aria-invalid="true"] {
  border-color: var(--crit);
}
.act {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.chosen {
  font-size: var(--text-sm);
  color: var(--muted);
}
.note,
.err {
  margin: 0;
  font-size: var(--text-xs);
}
.note {
  color: var(--muted);
}
.warn {
  color: var(--warn);
}
.err {
  color: var(--crit);
}
.pick {
  justify-self: start;
}
</style>
