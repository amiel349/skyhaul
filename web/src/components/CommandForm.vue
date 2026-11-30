<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import type { DirectCommandType, DroneLiveState } from "../api/types";
import { blockedReason } from "../commands/availability";
import { COMMAND_TYPES, FIELDS, parsePoint, validatePayload, type FieldErrors, type FieldName } from "../commands/payload";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useMapPickStore } from "../stores/mapPick";
import AppButton from "./AppButton.vue";
import AppSelect from "./AppSelect.vue";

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
const typeOptions = computed(() =>
  COMMAND_TYPES.map((name) => {
    const disabled = Boolean(reasons.value.get(name));
    return { value: name, label: disabled ? `${name} (unavailable)` : name, disabled };
  }),
);
// A disabled option cannot be reached from the keyboard, so the reasons are also text that describes the select.
const unavailable = computed(() => {
  const byReason = new Map<string, DirectCommandType[]>();
  for (const [name, reason] of reasons.value) {
    if (reason) byReason.set(reason, [...(byReason.get(reason) ?? []), name]);
  }
  return [...byReason].map(([reason, names]) => ({ reason, names: names.join(", ") }));
});
const blocked = computed(() => reasons.value.get(type.value) ?? null);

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
    <p
      v-if="linkLost"
      class="warn"
      role="status"
      data-testid="command-link-warning"
    >
      Link lost. The drone may not receive this command. You can still send it.
    </p>
    <div class="row">
      <AppSelect
        id="command-type"
        :model-value="type"
        label="Command"
        :options="typeOptions"
        :aria-describedby="unavailable.length > 0 ? 'command-unavailable' : undefined"
        data-testid="command-type"
        @update:model-value="pick($event)"
      />
      <div
        v-if="unavailable.length > 0"
        id="command-unavailable"
        class="unavailable"
        data-testid="command-unavailable"
      >
        Unavailable now:
        <ul>
          <li
            v-for="group in unavailable"
            :key="group.reason"
          >
            {{ group.names }}: {{ group.reason }}.
          </li>
        </ul>
      </div>
    </div>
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
          :variant="mapPick.active && !mapPick.placing && !mapPick.routing ? 'primary' : 'secondary'"
          :aria-pressed="mapPick.active && !mapPick.placing && !mapPick.routing ? 'true' : 'false'"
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
    <p
      v-if="blocked"
      id="command-blocked"
      class="warn"
      role="status"
      data-testid="command-blocked"
    >
      {{ type }} is unavailable: {{ blocked }}.
    </p>
    <AppButton
      type="submit"
      class="send"
      variant="primary"
      :loading="sending"
      :disabled="blocked !== null"
      :aria-describedby="blocked ? 'command-blocked' : undefined"
      data-testid="command-send"
    >
      {{ sending ? "Sending..." : "Send" }}
    </AppButton>
  </form>
</template>

<style scoped>
.form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.row {
  display: grid;
  gap: 4px;
}
label {
  font-size: 11px;
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
input {
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 7px 10px;
  font: inherit;
  min-width: 0;
}
input:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
input[aria-invalid="true"] {
  border-color: var(--crit);
}
.err,
.warn {
  margin: 0;
  font-size: 12px;
}
.err {
  color: var(--crit);
}
.warn {
  padding: 8px 10px;
  border: 1px solid var(--warn);
  border-radius: 6px;
  color: var(--warn);
}
.unavailable ul {
  list-style: none;
  margin: 0;
  padding: 0;
}
.unavailable {
  font-size: 12px;
  color: var(--muted);
  overflow-wrap: anywhere;
}
.pick {
  justify-self: start;
}
.send {
  align-self: flex-start;
}
</style>
