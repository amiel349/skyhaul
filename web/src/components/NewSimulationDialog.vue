<script setup lang="ts">
// "New simulation": how many drones, where they start (random, or picked on the map) and whether they
// patrol. While points are being picked the dialog steps aside, because a modal dialog covers the map;
// what was chosen is kept and the dialog returns with the last point or with Cancel on the map.
import { computed, onBeforeUnmount, ref, useId, watch } from "vue";
import { DEFAULT_START, useSandboxStore } from "../stores/sandbox";
import { useAuthStore } from "../stores/auth";
import { useMapPickStore } from "../stores/mapPick";
import AppButton from "./AppButton.vue";
import AppSelect from "./AppSelect.vue";
import ConfirmDialog from "./ConfirmDialog.vue";

const props = defineProps<{ open: boolean }>();
const emit = defineEmits<{ close: [] }>();

const auth = useAuthStore();
const sandbox = useSandboxStore();
const mapPick = useMapPickStore();
const id = useId();

const count = ref(String(DEFAULT_START.drone_count));
const where = ref<"random" | "map">("random");
const patrols = ref(true);
const error = ref("");
const busy = ref(false);

const DRONE_COUNTS = Array.from({ length: 10 }, (_, i) => ({ value: String(i + 1), label: String(i + 1) }));
const wanted = computed(() => Number(count.value));
const placed = computed(() => mapPick.positions.length);
const incomplete = computed(() => where.value === "map" && placed.value !== wanted.value);
/** A run that this one would end. */
const replaces = computed(() => sandbox.live);

// Every opening starts from the defaults.
watch(
  () => props.open,
  (open) => {
    if (!open) return;
    count.value = String(DEFAULT_START.drone_count);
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
      <AppSelect
        v-model="count"
        label="Drones"
        :options="DRONE_COUNTS"
        :disabled="busy"
        data-testid="new-simulation-count"
      />
      <fieldset :disabled="busy">
        <legend>Start positions</legend>
        <label>
          <input
            v-model="where"
            type="radio"
            value="random"
            :name="`${id}-where`"
            data-testid="new-simulation-random"
          >
          Random
        </label>
        <label>
          <input
            v-model="where"
            type="radio"
            value="map"
            :name="`${id}-where`"
            data-testid="new-simulation-on-map"
          >
          Pick on the map
        </label>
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
      <label class="check">
        <input
          v-model="patrols"
          type="checkbox"
          :disabled="busy"
          data-testid="new-simulation-patrols"
        >
        Patrol missions
      </label>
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
  gap: 12px;
}
fieldset {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  border: 0;
}
legend {
  margin-bottom: 4px;
  padding: 0;
  font-size: var(--text-xs);
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
label {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
}
input {
  margin: 0;
  accent-color: var(--accent);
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
