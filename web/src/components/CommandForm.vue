<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, useId, useTemplateRef, watch } from "vue";
import type { Command, DirectCommandType, DroneLiveState, Mission } from "../api/types";
import { blockedReason } from "../commands/availability";
import { COMMAND_LABEL, FLY_TO_LABEL, commandLabel, commandOutcome, flyToOutcome } from "../commands/outcome";
import { COMMAND_TYPES, FIELDS, parsePoint, validatePayload, type FieldErrors, type FieldName } from "../commands/payload";
import { useCommandsStore } from "../stores/commands";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { isLive, useMissionsStore } from "../stores/missions";
import { useSelectionStore } from "../stores/selection";
import AppButton from "./AppButton.vue";
import AppSelect from "./AppSelect.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import Disclosure from "./Disclosure.vue";
import IconButton from "./IconButton.vue";
import SegmentedControl, { type SegmentOption } from "./SegmentedControl.vue";
import { usePopover } from "./usePopover";

const props = defineProps<{
  droneId: string;
  linkLost: boolean;
  liveState: DroneLiveState | null;
  /** The Abort menu opens Go to on a specific mission and asks for confirmation before sending. */
  abortMission?: Mission;
}>();
const emit = defineEmits<{ cancel: [] }>();

const commands = useCommandsStore();
const connection = useConnectionStore();
const mapPick = useMapPickStore();
const missions = useMissionsStore();
const selection = useSelectionStore();
const fleet = useFleetStore();
let draftOwner = props.droneId;
let restored = props.abortMission ? undefined : selection.commandDrafts.get(draftOwner);
const type = ref<DirectCommandType>(props.abortMission ? "GOTO" : restored?.type ?? "ARM");
const values = reactive<Partial<Record<FieldName, string>>>({ ...restored?.values });
const fieldErrors = ref<FieldErrors>({});
const error = ref<string | null>(null);
const sending = ref(false);
const confirming = ref(false);
const pickButton = useTemplateRef<InstanceType<typeof AppButton>[]>("pickButton");
const missionWarningId = useId();

const reportedMission = computed(() => {
  const id = props.liveState?.mission_id;
  const mission = id ? missions.byId.get(id) : undefined;
  return mission?.drone_id === props.droneId ? mission : undefined;
});
const liveMission = computed(() => {
  const reported = reportedMission.value;
  return props.abortMission ?? (reported && isLive(reported.state) ? reported : missions.liveOf(props.droneId));
});
const redirect = computed(() => {
  const current = liveMission.value;
  return type.value === "GOTO" && current ? { id: current.id, title: missions.titleOf(current) } : null;
});
const unknownMission = computed(() =>
  !liveMission.value && Boolean(props.liveState?.mission_id) && !reportedMission.value,
);
const gotoTargetFields = FIELDS.GOTO.filter(({ name }) => name !== "speed_mps");

const updatesLive = computed(() => connection.status === "live" && !props.linkLost && props.liveState?.link !== "LOST");
const lastPhase = computed(() => props.liveState?.flight_state);
const ground = computed(() => lastPhase.value === "LANDED" || lastPhase.value === "ARMED");
const landedGoTo = computed(() => lastPhase.value === "LANDED" && !liveMission.value && !unknownMission.value);
const actionLabel = (command: DirectCommandType): string =>
  command === "GOTO" && landedGoTo.value ? FLY_TO_LABEL : COMMAND_LABEL[command];
const submitLabel = computed(() => {
  if (sending.value) return "Sending…";
  if (props.abortMission) return "Review Go to";
  if (landedGoTo.value && type.value === "GOTO") return FLY_TO_LABEL;
  return `Send ${COMMAND_LABEL[type.value]}`;
});
const fields = computed(() => redirect.value ? gotoTargetFields : FIELDS[type.value]);

// What the drone is certain to refuse now (commands/availability.ts).
const reasons = computed(
  () =>
    new Map(
      COMMAND_TYPES.map((name) => {
        const checked = name === "GOTO" && landedGoTo.value ? "ARM" : name;
        return [name, blockedReason(checked, props.liveState, updatesLive.value)] as const;
      }),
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
    label: actionLabel(name),
    disabled: Boolean(reasons.value.get(name)),
  })),
);
// The commands the drone would refuse now, by reason, in the ⓘ popover: not a permanent warning on every drone.
const unavailable = computed(() => {
  const byReason = new Map<string, string[]>();
  for (const [name, reason] of reasons.value) {
    if (reason) byReason.set(reason, [...(byReason.get(reason) ?? []), actionLabel(name)]);
  }
  return [...byReason].map(([reason, names]) => ({ reason, names: names.join(", ") }));
});
const deliveryUncertain = computed(() => props.linkLost || props.liveState?.link === "LOST" || connection.status === "reconnecting");
const redirectBusy = computed(() => {
  const id = redirect.value?.id;
  if (!id) return false;
  if (missions.pending.has(id)) return true;
  const latest = commands.forDrone(props.droneId).find((row) => row.mission_id === id && row.type === "GOTO");
  return latest?.status === "PENDING" || latest?.status === "SENT";
});

const infoRoot = ref<HTMLElement | null>(null);
const infoButton = ref<InstanceType<typeof IconButton> | null>(null);
const info = usePopover(infoRoot, () => infoButton.value?.focus());
const infoId = useId();

// The answer to the command just sent shows right under the action, and follows it to its ACK, NACK or timeout.
const sent = shallowRef<Command[]>([]);
const liveResults = computed(() => sent.value.map((command) =>
  commands.forDrone(command.drone_id).find((row) => row.id === command.id) ?? command,
));
const lastResult = computed(() => liveResults.value.at(-1));
const waitingForFlyTo = computed(() =>
  type.value === "GOTO" && liveResults.value.length > 1
  && liveResults.value.some(({ status }) => status === "PENDING" || status === "SENT"),
);
const blocked = computed(() =>
  reasons.value.get(type.value)
    ?? (type.value === "GOTO" && unknownMission.value ? "Mission details are unavailable" : null)
    ?? ((redirectBusy.value || waitingForFlyTo.value) ? "Waiting for the drone’s reply" : null),
);
let sentTarget: typeof mapPick.target = null;
watch(() => lastResult.value?.status, (status) => {
  if (status === "ACKED" && type.value === "GOTO" && sentTarget && mapPick.target === sentTarget) mapPick.setTarget(null);
});

const outcome = computed(() => {
  const row = lastResult.value;
  if (!row) return null;
  return liveResults.value.length > 1
    ? flyToOutcome(liveResults.value)
    : commandOutcome(row, commandLabel(row.type));
});

const showRedirectWarning = computed(() => redirect.value && (!outcome.value || !redirectBusy.value));

let chosen = Boolean(restored || props.abortMission);
let aircraftGeneration = 0;
const suggested = computed<DirectCommandType>(() => {
  // A lost link still has a last reported phase. Keep the controls available.
  if (!lastPhase.value || lastPhase.value === "LANDED") return "ARM";
  if (lastPhase.value === "ARMED") return "TAKEOFF";
  return reasons.value.get("GOTO") ? "RETURN_HOME" : "GOTO";
});

let submittedDraft: { type: DirectCommandType; values: Partial<Record<FieldName, string>> } | null = null;
function stashDraft(): void {
  const sentValues = submittedDraft?.values;
  const matchesSent = submittedDraft?.type === type.value && FIELDS[type.value].every((field) => values[field.name] === sentValues?.[field.name]);
  if (matchesSent && (sending.value || (lastResult.value && !liveResults.value.some((row) => row.status === "NACKED")))) {
    selection.commandDrafts.delete(draftOwner);
  } else if (Object.values(values).some((value) => value.trim())) {
    selection.commandDrafts.set(draftOwner, { type: type.value, values: { ...values } });
  } else {
    selection.commandDrafts.delete(draftOwner);
  }
}

watch(() => props.droneId, (id) => {
  stashDraft();
  draftOwner = id;
  submittedDraft = null;
  restored = selection.commandDrafts.get(id);
  aircraftGeneration++;
  chosen = Boolean(restored || lastPhase.value);
  sent.value = [];
  type.value = restored?.type ?? suggested.value;
});
watch(lastPhase, (phase) => {
  // Initialise from the first report if the operator has not interacted.
  if (chosen || !phase) return;
  chosen = true;
  type.value = suggested.value;
}, { immediate: true });

const nextAction = computed(() =>
  blocked.value && type.value !== suggested.value && !reasons.value.get(suggested.value) ? suggested.value : null,
);

function pick(value: string): void {
  chosen = true;
  type.value = value as DirectCommandType;
}

async function pickQuick(value: string): Promise<void> {
  const drone = props.droneId;
  pick(value);
  await nextTick();
  if (value === "GOTO" && type.value === value && props.droneId === drone && !blocked.value && !mapPick.active) {
    mapPick.start();
  }
}

// A new type or another drone starts a fresh form.
watch([type, () => props.droneId], () => {
  for (const key of Object.keys(values)) delete values[key as FieldName];
  fieldErrors.value = {};
  error.value = null;
  mapPick.resetTarget();
  if (restored) {
    Object.assign(values, restored.values);
    restored = undefined;
  }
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
  },
);

// The marker follows the typed numbers and is removed while they are not a valid point.
watch(
  () => [values.lat, values.lon, values.altitude_m],
  () => {
    const point = type.value === "GOTO" ? parsePoint(values) : null;
    const altitude = Number(values.altitude_m);
    mapPick.setTarget(point && {
      ...point,
      ...(values.altitude_m?.trim() && Number.isFinite(altitude) ? { altitude_m: altitude } : {}),
    });
  },
  { immediate: true },
);
restored = undefined;

onMounted(() => {
  if (!props.abortMission) return;
  mapPick.start();
  const button = pickButton.value?.[0]?.$el;
  if (button instanceof HTMLElement) button.focus({ preventScroll: true });
});

onBeforeUnmount(() => {
  if (!props.abortMission && (selection.selectedId === draftOwner || fleet.drones.has(draftOwner))) stashDraft();
  aircraftGeneration++;
  mapPick.resetTarget();
});

function show(message: string): void {
  error.value = message;
}

async function submit(confirmed = false): Promise<void> {
  if (sending.value || blocked.value) return;
  chosen = true;
  error.value = null;
  sent.value = [];
  const mission = redirect.value;
  const checked = validatePayload(type.value, mission ? { ...values, speed_mps: undefined } : values);
  if (!checked.ok) {
    fieldErrors.value = checked.errors;
    return;
  }
  fieldErrors.value = {};
  if (type.value === "GOTO" && mapPick.targeting) mapPick.cancel();
  if (props.abortMission && !confirmed) {
    confirming.value = true;
    return;
  }
  confirming.value = false;
  const submitted = aircraftGeneration;
  const submittedType = type.value;
  submittedDraft = { type: submittedType, values: { ...values } };
  const label = actionLabel(submittedType);
  const isFlyTo = submittedType === "GOTO" && landedGoTo.value;
  const target = mapPick.target;
  sending.value = true;
  try {
    const { lat, lon, altitude_m, speed_mps } = checked.payload;
    const point = lat === undefined || lon === undefined || altitude_m === undefined
      ? null : { lat, lon, altitude_m };
    if ((mission || isFlyTo) && !point) return;
    if (mission && point) {
      const [command] = await missions.act(mission.id, "abort", {
        action: "GOTO",
        target: point,
      }) ?? [];
      if (submitted !== aircraftGeneration) return;
      if (command) {
        sentTarget = target?.lat === lat && target?.lon === lon ? target : null;
        sent.value = [command];
      } else show(missions.actionError.get(mission.id) ?? "Could not send Go to");
      return;
    }
    const result = isFlyTo && point
      ? await commands.flyTo(props.droneId, { ...point, speed_mps })
      : await commands.send(props.droneId, submittedType, checked.payload);
    if (submitted !== aircraftGeneration) return;
    if (result.ok) {
      sentTarget = submittedType === "GOTO" && target?.lat === lat && target?.lon === lon ? target : null;
      sent.value = "commands" in result ? result.commands : [result.command];
      return;
    }
    if (type.value !== submittedType) {
      show(`${label} could not be sent. ${result.message}`);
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

// Go to… from the first-action card: the same as choosing it here.
watch(
  () => selection.goToRequest,
  (droneId) => {
    if (droneId === null || droneId !== props.droneId || props.abortMission) return;
    selection.goToRequest = null;
    void pickQuick("GOTO").then(() => {
      // The card that asked is hidden by the pick: the keyboard goes to the pick bar's Cancel.
      if (mapPick.active) mapPick.focusCancel = true;
    });
  },
  { immediate: true },
);
</script>

<template>
  <form
    class="form"
    novalidate
    :aria-label="abortMission ? 'Redirect mission' : 'Send a command'"
    data-testid="command-form"
    @submit.prevent="submit()"
  >
    <div
      v-if="!abortMission"
      class="quick"
    >
      <SegmentedControl
        v-if="!ground"
        :model-value="type"
        label="Quick actions"
        :options="quickOptions"
        @update:model-value="void pickQuick($event)"
      />
      <AppButton
        v-else-if="landedGoTo && type !== 'GOTO'"
        size="sm"
        :disabled="Boolean(reasons.get('GOTO'))"
        :reason="reasons.get('GOTO') ?? undefined"
        data-testid="command-quick-goto"
        @click="void pickQuick('GOTO')"
      >
        {{ FLY_TO_LABEL }}…
      </AppButton>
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
      v-if="!abortMission"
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
          ref="pickButton"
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
    <p
      v-if="showRedirectWarning"
      :id="missionWarningId"
      class="note warn"
      role="status"
    >
      Sending Go to will end <strong>{{ redirect?.title }}</strong>.
    </p>
    <div class="act">
      <AppButton
        type="submit"
        variant="primary"
        :loading="sending"
        :disabled="blocked !== null"
        :reason="blocked ?? undefined"
        :aria-describedby="showRedirectWarning ? missionWarningId : undefined"
        data-testid="command-send"
        @focus="chosen = true"
        @pointerenter="chosen = true"
      >
        {{ submitLabel }}
      </AppButton>
      <AppButton
        v-if="abortMission"
        variant="ghost"
        :disabled="sending || redirectBusy"
        :reason="sending ? 'Sending Go to' : redirectBusy ? 'Waiting for the drone’s reply' : undefined"
        @click="emit('cancel')"
      >
        Cancel redirect
      </AppButton>
    </div>
    <p
      v-if="blocked && (!(redirectBusy || waitingForFlyTo) || !outcome)"
      class="note warn"
      role="status"
      data-testid="command-blocked"
    >
      {{ actionLabel(type) }} is unavailable: {{ blocked }}.
    </p>
    <AppButton
      v-if="nextAction"
      size="sm"
      class="pick"
      @click="pick(nextAction)"
    >
      Choose {{ actionLabel(nextAction) }}
    </AppButton>
    <p
      v-if="deliveryUncertain"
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
    <ConfirmDialog
      v-if="abortMission"
      :open="confirming"
      title="Abort the mission?"
      confirm-label="Abort and go to"
      :confirm-disabled="blocked !== null"
      testid="mission-goto-dialog"
      @confirm="submit(true)"
      @cancel="confirming = false"
    >
      <strong>{{ redirect?.title }}</strong> will end and the drone will fly to the selected point at {{ Number(values.altitude_m) }} m.
      <p
        v-if="blocked"
        class="note warn"
        role="status"
      >
        Go to is unavailable: {{ blocked }}.
      </p>
    </ConfirmDialog>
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
  margin-inline-start: auto;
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
