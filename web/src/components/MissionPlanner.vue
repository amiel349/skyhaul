<script setup lang="ts">
// Plan a mission for the selected drone: waypoints from clicks on the map or typed in, then "Save plan"
// or "Save and launch". The limits are the contract's, the same as for GOTO (commands/payload.ts).
import { computed, onBeforeUnmount, ref, watch } from "vue";
import type { Mission, Waypoint } from "../api/types";
import { missionBlockedReason } from "../commands/availability";
import { parsePoint, validatePayload, type FieldName } from "../commands/payload";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useMissionsStore } from "../stores/missions";
import { useSelectionStore } from "../stores/selection";
import AppButton from "./AppButton.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import { missionTitle } from "../missions/title";

/** The contract's limit (MissionCreate.waypoints.maxItems). */
const MAX_WAYPOINTS = 50;
const DEFAULT_ALTITUDE_M = "30";
/** The contract's limit (MissionCreate.name.maxLength). */
const MAX_NAME = 80;

const FIELDS = [
  { name: "lat", label: "Latitude" },
  { name: "lon", label: "Longitude" },
  { name: "altitude_m", label: "Altitude (m)" },
] as const;
type WaypointField = (typeof FIELDS)[number]["name"];
type Row = { key: number } & Record<WaypointField, string>;

const connection = useConnectionStore();
const fleet = useFleetStore();
const mapPick = useMapPickStore();
const missions = useMissionsStore();
const selection = useSelectionStore();

const drone = computed(() => (selection.selectedId ? fleet.drones.get(selection.selectedId) : undefined));
const rows = ref<Row[]>([]);
const name = ref("");
/** The live mission the dispatcher is asked to replace, as it was when "Save and launch" was pressed. */
const replacing = ref<Mission | null>(null);
/** A replace is running (save, abort): the form stays shut until it is done. */
const working = ref(false);
/** The server's 422 messages by field path; any change of the draft clears them. */
const serverFields = ref<Record<string, string[]>>({});
const error = ref<string | null>(null);
let nextKey = 0;
let mounted = true;

const checked = computed(() => rows.value.map((row) => validatePayload("GOTO", row)));
const valid = computed(() => rows.value.length > 0 && checked.value.every((result) => result.ok));
const blocked = computed(() => missionBlockedReason(drone.value?.state ?? null, connection.status === "live"));
const full = computed(() => rows.value.length >= MAX_WAYPOINTS);

function fieldError(index: number, name: FieldName): string | null {
  const result = checked.value[index];
  const own = result && !result.ok ? result.errors[name] : undefined;
  return own ?? serverFields.value[`waypoints.${index}.${name}`]?.join(", ") ?? null;
}

/** Server messages that belong to no input of a waypoint. */
const otherFields = computed(() =>
  Object.entries(serverFields.value)
    .filter(([path]) => {
      const match = /^waypoints\.(\d+)\.(lat|lon|altitude_m)$/.exec(path);
      if (path === "name") return false;
      return !match || Number(match[1]) >= rows.value.length;
    })
    .map(([path, messages]) => `${path}: ${messages.join(", ")}`),
);

function add(lat = "", lon = ""): void {
  if (!full.value) rows.value.push({ key: ++nextKey, lat, lon, altitude_m: DEFAULT_ALTITUDE_M });
}

function clearServerErrors(): void {
  serverFields.value = {};
  error.value = null;
}

watch(
  () => mapPick.waypoint,
  (point) => {
    if (point && mapPick.routing && !missions.saving) add(point.lat.toFixed(6), point.lon.toFixed(6));
  },
);
watch([rows, name], clearServerErrors, { deep: true });

// A route is planned for one drone: another drone starts an empty one.
watch(
  () => drone.value?.id,
  () => {
    rows.value = [];
    mapPick.endRoute();
  },
);

// The map follows the draft; rows without a valid point are left out.
watch(
  () => rows.value.map((row) => parsePoint(row)),
  (points) => mapPick.setRoute({ points: points.filter((point) => point !== null), current: null }),
  { immediate: true },
);

onBeforeUnmount(() => {
  mounted = false;
  mapPick.endRoute();
  mapPick.setRoute(null);
});

/** Blank is no name: the server shows a title computed from the route. */
const sentName = (): string | null => name.value.trim() || null;

/** "Save and launch" for a drone that is flying asks first; "Save plan" never touches the live mission. */
function askOrSave(start: boolean): void {
  const target = drone.value;
  const live = target && start ? missions.liveOf(target.id) : undefined;
  if (live) replacing.value = live;
  else void save(start, false);
}

async function save(start: boolean, replace: boolean): Promise<void> {
  const target = drone.value;
  if (!target || !valid.value || (start && blocked.value)) return;
  const waypoints = checked.value.flatMap((result) => (result.ok ? [result.payload as Waypoint] : []));
  mapPick.endRoute();
  clearServerErrors();
  working.value = true;
  const result = replace
    ? await missions.replaceLive(target.id, waypoints, sentName())
    : await missions.create(target.id, waypoints, start, sentName());
  working.value = false;
  // No result: a save was already running. Not mounted: the dispatcher moved on while we waited.
  if (!result || !mounted) return;
  if (result.ok) {
    missions.open(result.mission.id);
    return;
  }
  serverFields.value = result.fields ?? {};
  error.value = result.message;
}

function confirmReplace(): void {
  replacing.value = null;
  void save(true, true);
}
</script>

<template>
  <section
    class="planner"
    aria-labelledby="planner-heading"
    data-testid="mission-planner"
  >
    <h3 id="planner-heading">
      New mission
    </h3>
    <p
      v-if="!drone"
      class="muted"
      data-testid="mission-planner-empty"
    >
      Select a drone to plan a mission
    </p>
    <form
      v-else
      class="form"
      novalidate
      aria-labelledby="planner-heading"
      @submit.prevent="save(false, false)"
    >
      <p
        class="muted"
        data-testid="mission-planner-drone"
      >
        For {{ drone.name }}
      </p>
      <fieldset
        class="draft"
        :disabled="missions.saving || working"
      >
        <div class="field">
          <label for="mission-name">Name (optional)</label>
          <input
            id="mission-name"
            v-model="name"
            type="text"
            autocomplete="off"
            :maxlength="MAX_NAME"
            :aria-invalid="serverFields.name ? 'true' : 'false'"
            :aria-describedby="serverFields.name ? 'mission-name-error' : undefined"
            data-testid="mission-name"
          >
          <span
            v-if="serverFields.name"
            id="mission-name-error"
            class="err"
            data-testid="mission-name-error"
          >{{ serverFields.name.join(", ") }}</span>
        </div>
        <div class="buttons">
          <AppButton
            size="sm"
            :variant="mapPick.routing ? 'primary' : 'secondary'"
            :aria-pressed="mapPick.routing ? 'true' : 'false'"
            :disabled="full"
            data-testid="mission-add-on-map"
            @click="mapPick.routing ? mapPick.endRoute() : mapPick.startRoute()"
          >
            Add on map
          </AppButton>
          <AppButton
            size="sm"
            :disabled="full"
            data-testid="mission-add-waypoint"
            @click="add()"
          >
            Add waypoint
          </AppButton>
        </div>
        <fieldset
          v-for="(row, index) in rows"
          :key="row.key"
          class="waypoint"
          :data-testid="`mission-waypoint-${index + 1}`"
        >
          <legend>Waypoint {{ index + 1 }}</legend>
          <div class="inputs">
            <div
              v-for="field in FIELDS"
              :key="field.name"
              class="field"
            >
              <label :for="`mission-${row.key}-${field.name}`">{{ field.label }}</label>
              <input
                :id="`mission-${row.key}-${field.name}`"
                v-model="row[field.name]"
                type="text"
                inputmode="decimal"
                autocomplete="off"
                required
                :aria-invalid="fieldError(index, field.name) ? 'true' : 'false'"
                :aria-describedby="
                  fieldError(index, field.name) ? `mission-${row.key}-${field.name}-error` : undefined
                "
                :data-testid="`mission-waypoint-${index + 1}-${field.name.replace('_', '-')}`"
              >
              <span
                v-if="fieldError(index, field.name)"
                :id="`mission-${row.key}-${field.name}-error`"
                class="err"
                :data-testid="`mission-waypoint-${index + 1}-${field.name.replace('_', '-')}-error`"
              >{{ fieldError(index, field.name) }}</span>
            </div>
          </div>
          <AppButton
            size="sm"
            variant="ghost"
            class="remove"
            :aria-label="`Remove waypoint ${index + 1}`"
            :data-testid="`mission-waypoint-${index + 1}-remove`"
            @click="rows.splice(index, 1)"
          >
            Remove
          </AppButton>
        </fieldset>
      </fieldset>
      <p
        v-if="rows.length === 0"
        id="mission-no-waypoints"
        class="muted"
        data-testid="mission-no-waypoints"
      >
        Add at least one waypoint
      </p>
      <p
        v-if="full"
        class="muted"
      >
        A mission has at most {{ MAX_WAYPOINTS }} waypoints
      </p>
      <div
        v-if="error"
        class="err"
        role="alert"
        data-testid="mission-save-error"
      >
        {{ error }}
        <div
          v-for="line in otherFields"
          :key="line"
        >
          {{ line }}
        </div>
      </div>
      <p
        v-if="blocked"
        id="mission-launch-blocked"
        class="warn"
        role="status"
        data-testid="mission-launch-blocked"
      >
        Launch is unavailable: {{ blocked }}.
      </p>
      <div class="buttons">
        <div class="action">
          <AppButton
            type="submit"
            :loading="missions.saving || working"
            :disabled="!valid"
            :aria-describedby="rows.length === 0 ? 'mission-no-waypoints mission-save-help' : 'mission-save-help'"
            data-testid="mission-save"
          >
            Save plan
          </AppButton>
          <p
            id="mission-save-help"
            class="muted"
          >
            Keeps it as PLANNED. Launch it later from the list.
          </p>
        </div>
        <div class="action">
          <AppButton
            variant="primary"
            :loading="missions.saving || working"
            :disabled="!valid || blocked !== null"
            :aria-describedby="blocked ? 'mission-launch-blocked mission-launch-help' : 'mission-launch-help'"
            data-testid="mission-save-launch"
            @click="askOrSave(true)"
          >
            Save and launch
          </AppButton>
          <p
            id="mission-launch-help"
            class="muted"
          >
            Saves it and sends it to the drone now.
          </p>
        </div>
      </div>
    </form>
    <ConfirmDialog
      :open="replacing !== null"
      title="Replace the live mission?"
      confirm-label="Abort and replace"
      testid="mission-replace-dialog"
      @confirm="confirmReplace"
      @cancel="replacing = null"
    >
      <p v-if="replacing">
        {{ drone?.name ?? replacing.drone_id }} is flying "{{ missionTitle(replacing) }}". Abort it with RETURN_HOME
        and launch the new plan when it lands?
      </p>
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.planner,
.form,
.draft,
.field {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.field {
  gap: 4px;
}
h3 {
  margin: 0;
  font-size: var(--text-md);
}
p {
  margin: 0;
}
fieldset {
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}
.waypoint {
  padding: 4px 10px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
legend {
  padding: 0 4px;
  font-size: var(--text-xs);
}
.inputs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  align-items: start;
  gap: 6px;
}
label {
  font-size: var(--text-xs);
  color: var(--muted);
}
input {
  width: 100%;
  min-width: 0;
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  padding: 5px 6px;
  font: inherit;
  font-size: var(--text-xs);
}
input[aria-invalid="true"] {
  border-color: var(--crit);
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.remove {
  margin-top: 4px;
}
.action {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  max-width: 200px;
}
.muted {
  color: var(--muted);
  font-size: var(--text-xs);
}
.err {
  color: var(--crit);
  font-size: var(--text-xs);
  overflow-wrap: anywhere;
}
.warn {
  padding: 8px 10px;
  border: 1px solid var(--warn);
  border-radius: var(--radius-md);
  color: var(--warn);
  font-size: var(--text-xs);
}
</style>
