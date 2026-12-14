<script setup lang="ts">
// "New simulation": how many drones, where they start (random, or picked on the map) and whether they
// patrol. While points are being picked the dialog steps aside, because a modal dialog covers the map;
// what was chosen is kept and the dialog returns with the last point or with Cancel on the map.
import { computed, onBeforeUnmount, ref, useId, watch } from "vue";
import { DEFAULT_START, useSandboxStore } from "../stores/sandbox";
import { useAuthStore } from "../stores/auth";
import { useMapPickStore } from "../stores/mapPick";
import AppButton from "./AppButton.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import IconButton from "./IconButton.vue";

const props = defineProps<{ open: boolean }>();
const emit = defineEmits<{ close: [] }>();

const auth = useAuthStore();
const sandbox = useSandboxStore();
const mapPick = useMapPickStore();
const id = useId();

const count = ref(DEFAULT_START.drone_count);
const where = ref<"random" | "map">("random");
const patrols = ref(true);
const error = ref("");
const busy = ref(false);

/** A typed count stays inside 1–10. Anything else falls back to the default. */
function clampCount(value: number): number {
  if (!Number.isInteger(value)) return DEFAULT_START.drone_count;
  return Math.min(10, Math.max(1, value));
}
const wanted = computed(() => clampCount(count.value));
const placed = computed(() => mapPick.positions.length);
const incomplete = computed(() => where.value === "map" && placed.value !== wanted.value);
/** A run that this one would end. */
const replaces = computed(() => sandbox.live);

// Every opening starts from the defaults.
watch(
  () => props.open,
  (open) => {
    if (!open) return;
    count.value = DEFAULT_START.drone_count;
    where.value = "random";
    patrols.value = true;
    error.value = "";
    mapPick.clearPositions();
  },
  { immediate: true },
);
// Points picked for another number of drones, or no longer wanted, are dropped.
watch([count, where], () => mapPick.clearPositions());

onBeforeUnmount(() => props.open && mapPick.clearPositions());

function step(delta: number): void {
  count.value = clampCount(count.value + delta);
}

function close(): void {
  mapPick.clearPositions();
  emit("close");
}

async function confirm(): Promise<void> {
  if (busy.value || incomplete.value) return;
  error.value = "";
  busy.value = true;
  const result = await sandbox.start({
    drone_count: wanted.value,
    patrols: patrols.value,
    ...(where.value === "map" ? { positions: mapPick.positions.map(({ lat, lon }) => ({ lat, lon })) } : {}),
  });
  busy.value = false;
  // With no run left, a visitor gets a whole page about what happened. Otherwise it is said here.
  if (result.ok || (auth.isVisitor && !sandbox.live)) close();
  else error.value = result.message;
}
</script>

<template>
  <ConfirmDialog
    :open="open && !mapPick.placing"
    title="New simulation"
    confirm-label="Start simulation"
    confirm-variant="primary"
    :confirm-disabled="incomplete"
    :busy="busy"
    testid="new-simulation-dialog"
    @confirm="void confirm()"
    @cancel="close"
  >
    <form
      class="form"
      @submit.prevent="void confirm()"
    >
      <p
        v-if="replaces"
        class="warn"
        data-testid="new-simulation-warning"
      >
        This replaces the current simulation. Its drones, missions, alerts and commands are removed.
      </p>
      <div class="stepper">
        <label :for="`${id}-count`">Drones</label>
        <div class="step">
          <IconButton
            icon="minus"
            label="Fewer drones"
            :disabled="busy || wanted <= 1"
            @click="step(-1)"
          />
          <input
            :id="`${id}-count`"
            v-model.number="count"
            type="number"
            min="1"
            max="10"
            step="1"
            inputmode="numeric"
            :disabled="busy"
            data-testid="new-simulation-count"
            @change="count = wanted"
          >
          <IconButton
            icon="plus"
            label="More drones"
            :disabled="busy || wanted >= 10"
            @click="step(1)"
          />
        </div>
      </div>
      <fieldset :disabled="busy">
        <legend>Start positions</legend>
        <div class="choices">
          <label class="choice">
            <input
              v-model="where"
              type="radio"
              value="random"
              :name="`${id}-where`"
              data-testid="new-simulation-random"
            >
            Random
          </label>
          <label class="choice">
            <input
              v-model="where"
              type="radio"
              value="map"
              :name="`${id}-where`"
              data-testid="new-simulation-on-map"
            >
            Pick on the map
          </label>
        </div>
        <div
          v-if="where === 'map'"
          class="placing"
        >
          <span
            role="status"
            data-testid="new-simulation-placed"
          >{{ placed }} of {{ wanted }} placed</span>
          <AppButton
            size="sm"
            data-testid="new-simulation-place"
            @click="mapPick.startPlacing(wanted)"
          >
            {{ placed > 0 ? "Place again" : "Place on the map" }}
          </AppButton>
        </div>
      </fieldset>
      <label class="switch">
        <span>Patrol missions</span>
        <input
          v-model="patrols"
          type="checkbox"
          role="switch"
          :disabled="busy"
          :aria-describedby="patrols ? undefined : `${id}-patrol-hint`"
          data-testid="new-simulation-patrols"
        >
      </label>
      <!-- Only when off: an unexplained landed fleet looked like a fault in the rehearsal. -->
      <p
        v-if="!patrols"
        :id="`${id}-patrol-hint`"
        class="hint"
      >
        The drones wait on the ground for your commands.
      </p>
      <p
        v-if="error"
        class="err"
        role="alert"
        data-testid="new-simulation-error"
      >
        {{ error }}
      </p>
    </form>
  </ConfirmDialog>
</template>

<style scoped>
.form {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.stepper {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}
.stepper label {
  font-size: var(--text-sm);
}
.step {
  display: flex;
  align-items: center;
  gap: var(--space-1);
}
.step input {
  width: 48px;
  height: 32px;
  margin: 0;
  padding: 0;
  text-align: center;
  font: inherit;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink);
  background: var(--panel-2);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
}
.step input::-webkit-outer-spin-button,
.step input::-webkit-inner-spin-button {
  appearance: none;
  margin: 0;
}
fieldset {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin: 0;
  padding: 0;
  border: 0;
}
legend {
  margin-bottom: var(--space-1);
  padding: 0;
  font-size: var(--text-xs);
  color: var(--muted);
}
.choices {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-2);
}
.choice {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-height: 32px;
  padding: var(--space-2);
  font-size: var(--text-sm);
  cursor: pointer;
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
}
.choice:has(input:checked) {
  background: var(--tint-accent);
  border-color: var(--accent);
}
.choice input {
  margin: 0;
  accent-color: var(--accent);
}
.hint {
  margin: calc(-1 * var(--space-2)) 0 0;
  font-size: var(--text-xs);
  color: var(--muted);
}
.switch {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  font-size: var(--text-sm);
  cursor: pointer;
}
.switch input {
  appearance: none;
  position: relative;
  flex: none;
  width: 36px;
  height: 20px;
  margin: 0;
  border: 1px solid var(--control-line);
  border-radius: var(--radius-lg);
  background: var(--panel-2);
  cursor: pointer;
}
.switch input::after {
  content: "";
  position: absolute;
  top: 2px;
  left: 2px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--ink);
}
.switch input:checked {
  background: var(--accent);
  border-color: var(--accent);
}
.switch input:checked::after {
  left: 18px;
  background: var(--on-accent);
}
.switch input:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.placing {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.warn,
.err {
  margin: 0;
}
.warn {
  padding: 8px 10px;
  border: 1px solid var(--warn);
  border-radius: var(--radius-md);
  color: var(--warn);
}
.err {
  color: var(--crit);
}
</style>
