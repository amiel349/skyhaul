<script setup lang="ts">
// Plan a mission for the selected drone: stops from clicks on the map or typed in as compact numbered
// rows, then "Save plan" or "Save and launch". The limits are the contract's, the same as for GOTO
// (commands/payload.ts). What each save does is in an info tooltip on its button, not in a paragraph.
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import type { Mission, Waypoint } from "../api/types";
import { missionBlockedReason } from "../commands/availability";
import { parsePoint, validatePayload, type FieldName } from "../commands/payload";
import { useConnectionStore } from "../stores/connection";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useMissionsStore } from "../stores/missions";
import { useSelectionStore } from "../stores/selection";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import AppSelect from "./AppSelect.vue";
import AppTooltip from "./AppTooltip.vue";
import ConfirmDialog from "./ConfirmDialog.vue";
import IconButton from "./IconButton.vue";

/** The contract's limit (MissionCreate.waypoints.maxItems). */
const MAX_WAYPOINTS = 50;
const DEFAULT_ALTITUDE_M = "30";
/** The contract's limit (MissionCreate.name.maxLength). */
const MAX_NAME = 80;

const FIELDS = [
  { name: "lat", label: "Latitude", unit: "°" },
  { name: "lon", label: "Longitude", unit: "°" },
  { name: "altitude_m", label: "Altitude (m)", unit: "m" },
] as const;
const SAVE_HELP = "Keeps it as Planned. Launch it later from the list.";
const LAUNCH_HELP = "Saves it and sends it to the drone now.";

type WaypointField = (typeof FIELDS)[number]["name"];
type Row = { key: number } & Record<WaypointField, string>;

const connection = useConnectionStore();
const fleet = useFleetStore();
const mapPick = useMapPickStore();
const missions = useMissionsStore();
const selection = useSelectionStore();

const drone = computed(() => (selection.selectedId ? fleet.drones.get(selection.selectedId) : undefined));
let draftOwner = selection.selectedId;
const restored = draftOwner ? selection.missionDrafts.get(draftOwner) : undefined;
const rows = ref<Row[]>(restored?.stops.map((stop, index) => ({ ...stop, key: index + 1 })) ?? []);
const name = ref(restored?.name ?? "");
const editing = ref<number | null>(firstInvalidStop() ?? rows.value[0]?.key ?? null);
/** The live mission the dispatcher is asked to replace, as it was when "Save and launch" was pressed. */
const replacing = ref<Mission | null>(null);
/** A replace is running (save, abort): the form stays shut until it is done. */
const working = ref(false);
/** The server's 422 messages by field path; any change of the draft clears them. */
const serverFields = ref<Record<string, string[]>>({});
const error = ref<string | null>(null);
let nextKey = rows.value.length;
let saved = false;
let draftGeneration = 0;
let mounted = true;

const checked = computed(() => rows.value.map((row) => validatePayload("GOTO", row)));
const valid = computed(() => rows.value.length > 0 && checked.value.every((result) => result.ok));
const blocked = computed(() => missionBlockedReason(drone.value?.state ?? null, connection.status === "live"));
const full = computed(() => rows.value.length >= MAX_WAYPOINTS);
const draftReason = computed(() => valid.value ? "" : rows.value.length ? "Fix the waypoint fields first" : "Add a waypoint to save");
const launchReason = computed(() => [draftReason.value, blocked.value].filter(Boolean).join(". "));

function firstInvalidStop(errors: Record<string, string[]> = {}): number | null {
  const bad = rows.value.find((row, index) =>
    !validatePayload("GOTO", row).ok || FIELDS.some((field) => errors[`waypoints.${index}.${field.name}`]?.length),
  );
  return bad?.key ?? null;
}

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
  if (full.value) return;
  const key = ++nextKey;
  rows.value.push({ key, lat, lon, altitude_m: DEFAULT_ALTITUDE_M });
  editing.value = key;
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

function currentDraft() {
  return {
    name: name.value,
    stops: rows.value.map(({ lat, lon, altitude_m }) => ({ lat, lon, altitude_m })),
  };
}

function stashDraft(): void {
  if (!draftOwner || working.value || saved) return;
  if (rows.value.length || name.value.trim()) {
    selection.missionDrafts.set(draftOwner, currentDraft());
  } else {
    selection.missionDrafts.delete(draftOwner);
  }
}

watch(() => selection.selectedId, (id) => {
  stashDraft();
  draftOwner = id;
  draftGeneration++;
  const next = id ? selection.missionDrafts.get(id) : undefined;
  rows.value = next?.stops.map((stop) => ({ ...stop, key: ++nextKey })) ?? [];
  name.value = next?.name ?? "";
  editing.value = firstInvalidStop() ?? rows.value[0]?.key ?? null;
  saved = false;
  mapPick.endRoute();
});

// The map follows the draft; rows without a valid point are left out.
watch(
  () => rows.value.map((row) => parsePoint(row)),
  (points) => mapPick.setRoute({ points: points.filter((point) => point !== null), current: null }),
  { immediate: true },
);

onBeforeUnmount(() => {
  if (selection.selectedId === draftOwner || (draftOwner && fleet.drones.has(draftOwner))) stashDraft();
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
  else void save(start, null);
}

/** `replace` is the live mission the person confirmed replacing, if any. */
async function save(start: boolean, replace: Mission | null): Promise<void> {
  const target = drone.value;
  if (!target || !valid.value || (start && blocked.value)) return;
  const waypoints = checked.value.flatMap((result) => (result.ok ? [result.payload as Waypoint] : []));
  mapPick.endRoute();
  clearServerErrors();
  working.value = true;
  const submitted = currentDraft();
  const generation = draftGeneration;
  selection.missionDrafts.delete(target.id);
  const result = replace
    ? await missions.replaceLive(target.id, replace.id, waypoints, sentName())
    : await missions.create(target.id, waypoints, start, sentName());
  working.value = false;
  if (!result) return;
  if (!result.ok && fleet.drones.has(target.id) && !selection.missionDrafts.has(target.id)) {
    selection.missionDrafts.set(target.id, submitted);
  }
  if (!mounted || generation !== draftGeneration) {
    // Keep failures visible without putting another aircraft’s errors in the current form.
    if (!result.ok) missions.saveNotice = { droneId: target.id, text: `Mission request for ${target.name} failed. ${result.message}` };
    return;
  }
  if (result.ok) {
    saved = true;
    missions.open(result.mission.id);
    return;
  }
  serverFields.value = result.fields ?? {};
  editing.value = firstInvalidStop(serverFields.value) ?? editing.value;
  error.value = result.message;
}

function confirmReplace(): void {
  const confirmed = replacing.value;
  replacing.value = null;
  if (confirmed) void save(true, confirmed);
}

// No drone selected: the planner asks for one. Choosing it selects it (the planner comes back for that
// drone, see MissionPanel's key) and the new planner takes the focus from the picker, which is gone.
const PICKER_ID = "mission-planner-drone-picker";
const HEADING_ID = "planner-heading";
const pickerOptions = computed(() => [
  { value: "", label: "Choose a drone", disabled: true },
  ...fleet.list.map((d) => ({ value: d.id, label: d.name })),
]);
function choose(id: string): void {
  selection.plannerFocus = true;
  selection.select(id, { centre: true });
}

// Arriving from a New mission link: once the fleet is known, bring the planner into view (on a phone it is
// below the map and the fleet) and put the keyboard on the picker, or on the heading when a drone is set.
// The only drone of a fleet is chosen for the dispatcher. Choosing a drone may put a new planner in this
// one's place (MissionPanel keys it by drone), so the target is found by its id after the render.
watch(
  () => [selection.plannerFocus, fleet.loaded.done || fleet.loaded.failed] as const,
  async ([wanted, known]) => {
    if (!wanted || !known) return;
    const [only, ...others] = fleet.list;
    if (!drone.value && only && others.length === 0) selection.select(only.id, { centre: true });
    selection.plannerFocus = false;
    await nextTick();
    const target = document.getElementById(PICKER_ID) ?? document.getElementById(HEADING_ID);
    target?.closest("section")?.scrollIntoView({ block: "start" });
    target?.focus({ preventScroll: true });
  },
  { immediate: true },
);
</script>

<template>
  <section
    class="planner"
    aria-labelledby="planner-heading"
    data-testid="mission-planner"
  >
    <h3
      :id="HEADING_ID"
      tabindex="-1"
    >
      New mission
    </h3>
    <template v-if="!drone">
      <AppSelect
        v-if="fleet.list.length > 0"
        :id="PICKER_ID"
        label="Plan for"
        model-value=""
        :options="pickerOptions"
        data-testid="mission-planner-drone-picker"
        @update:model-value="choose"
      />
      <p
        v-else-if="fleet.loaded.done"
        class="muted"
        data-testid="mission-planner-no-drones"
      >
        No drones in the fleet to plan for
      </p>
    </template>
    <form
      v-else
      class="form"
      novalidate
      aria-labelledby="planner-heading"
      @submit.prevent="save(false, null)"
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
        <div class="buttons">
          <AppButton
            size="sm"
            class="add-on-map"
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
        <ol
          v-if="rows.length > 0"
          class="stops"
          aria-label="Stops"
        >
          <li
            v-for="(row, index) in rows"
            :key="row.key"
          >
            <div
              class="stop"
              role="group"
              :aria-label="`Waypoint ${index + 1}`"
              :data-testid="`mission-waypoint-${index + 1}`"
            >
              <AppButton
                variant="ghost"
                size="sm"
                class="edit-stop"
                :aria-expanded="editing === row.key"
                @click="editing = editing === row.key ? null : row.key"
              >
                Edit waypoint {{ index + 1 }}
              </AppButton>
              <IconButton
                icon="close"
                :label="`Remove waypoint ${index + 1}`"
                :data-testid="`mission-waypoint-${index + 1}-remove`"
                @click="rows.splice(index, 1)"
              />
              <p
                v-if="editing !== row.key"
                class="stop-summary muted"
              >
                {{ row.lat || "—" }}°, {{ row.lon || "—" }}° · {{ row.altitude_m || "—" }} m
              </p>
              <div
                v-if="editing === row.key"
                class="stop-fields"
              >
                <div
                  v-for="field in FIELDS"
                  :key="field.name"
                  class="stop-field"
                >
                  <div>
                    <label :for="`mission-${row.key}-${field.name}`">{{ field.label }}</label><span
                      v-if="field.name !== 'altitude_m'"
                      class="muted"
                      aria-hidden="true"
                    > ({{ field.unit }})</span>
                  </div>
                  <input
                    :id="`mission-${row.key}-${field.name}`"
                    v-model="row[field.name]"
                    type="text"
                    inputmode="decimal"
                    autocomplete="off"
                    required
                    :aria-invalid="fieldError(index, field.name) ? 'true' : 'false'"
                    :aria-describedby="fieldError(index, field.name) ? `mission-${row.key}-${field.name}-error` : undefined"
                    :data-testid="`mission-waypoint-${index + 1}-${field.name.replace('_', '-')}`"
                  >
                </div>
              </div>
            </div>
            <template
              v-for="field in FIELDS"
              :key="field.name"
            >
              <span
                v-if="fieldError(index, field.name)"
                :id="`mission-${row.key}-${field.name}-error`"
                class="err"
                :data-testid="`mission-waypoint-${index + 1}-${field.name.replace('_', '-')}-error`"
              >{{ field.label }}: {{ fieldError(index, field.name) }}</span>
            </template>
          </li>
        </ol>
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
      </fieldset>
      <p
        v-if="rows.length === 0"
        id="mission-no-waypoints"
        class="muted"
        data-testid="mission-no-waypoints"
      >
        Add a waypoint to save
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
        <AppTooltip
          :text="SAVE_HELP"
          testid="mission-save-help"
        >
          <template #default="{ id }">
            <span class="action">
              <AppButton
                type="submit"
                :loading="missions.saving || working"
                :disabled="!valid"
                :reason="draftReason || undefined"
                :aria-describedby="id"
                data-testid="mission-save"
              >
                Save plan
              </AppButton>
              <AppIcon
                name="info"
                class="info"
              />
            </span>
          </template>
        </AppTooltip>
        <AppTooltip
          :text="LAUNCH_HELP"
          testid="mission-launch-help"
        >
          <template #default="{ id }">
            <span class="action">
              <AppButton
                variant="primary"
                :loading="missions.saving || working"
                :disabled="!valid || blocked !== null"
                :reason="launchReason || undefined"
                :aria-describedby="id"
                data-testid="mission-save-launch"
                @click="askOrSave(true)"
              >
                Save and launch
              </AppButton>
              <AppIcon
                name="info"
                class="info"
              />
            </span>
          </template>
        </AppTooltip>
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
        <strong>{{ drone?.name ?? replacing.drone_id }}</strong> is flying <strong>{{ missions.titleOf(replacing) }}</strong>.
        Abort it with RETURN_HOME and launch the new plan when it lands?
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
  gap: var(--space-2);
  min-width: 0;
}
.field {
  gap: var(--space-1);
}
/* Scrolled to from New mission: clear of the 52 px sticky app header. */
.planner {
  scroll-margin-top: calc(52px + var(--space-3));
}
h3 {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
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
.stops {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  margin: 0;
  padding: 0;
  list-style: none;
}
.stop {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--space-1);
  min-width: 0;
}
.edit-stop {
  justify-content: flex-start;
  flex: 1;
  min-width: 0;
  text-align: start;
}
.stop-summary {
  grid-column: 1 / -1;
  overflow-wrap: anywhere;
}
.stop-fields {
  grid-column: 1 / -1;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-1);
  padding: var(--space-1) 0;
}
.stop-field {
  display: grid;
  gap: var(--space-1);
  min-width: 0;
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
  padding: var(--space-1) var(--space-2);
  font: inherit;
  font-size: var(--text-sm);
}
.stop-fields input {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
}
input[aria-invalid="true"] {
  border-color: var(--crit);
}
.unit {
  font-size: var(--text-xs);
  color: var(--muted);
}
.buttons {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2) var(--space-3);
}
.add-on-map[aria-pressed="true"] {
  background: var(--tint-accent);
  border-color: var(--accent);
}
.action {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
}
.info {
  color: var(--muted);
}
.muted {
  color: var(--muted);
  font-size: var(--text-xs);
}
.err {
  display: block;
  color: var(--crit);
  font-size: var(--text-xs);
  overflow-wrap: anywhere;
}
.warn {
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--warn);
  border-radius: var(--radius-md);
  color: var(--warn);
  font-size: var(--text-xs);
}
</style>
