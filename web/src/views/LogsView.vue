<script setup lang="ts">
// The Logs page (admin only): the command history and the mission events of the fleet, newest first, read
// from the server with its filters and a cursor. Read-only, no live updates: Refresh reads the tab again.
// Gated by role here (the router and the nav); the server refuses everyone else with 403, shown as "Not allowed".
// Every cell is interpolated text, never HTML: names, details and event data come from drones and users.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { CommandLogEntry, CommandStatus, CommandType, MissionEventKind, MissionEventLogEntry } from "../api/types";
import AppButton from "../components/AppButton.vue";
import AppSelect from "../components/AppSelect.vue";
import DataTable from "../components/DataTable.vue";
import type { Column } from "../components/dataTable";
import { formatTimestamp } from "../components/format";
import StatusChip from "../components/StatusChip.vue";
import {
  COMMAND_STATUSES,
  COMMAND_TYPES,
  DASH,
  dataSummary,
  dataText,
  durationText,
  EVENT_KINDS,
  hasSeveralNamespaces,
  isUuid,
  rangeIsBackwards,
  STATUS_TONE,
  toUtcIso,
} from "../logs/view";
import { useAuthStore } from "../stores/auth";
import { useFleetStore } from "../stores/fleet";
import { useLogsStore, type CommandQuery, type EventQuery, type LogTab } from "../stores/logs";
import { useMissionsStore } from "../stores/missions";
import { useSandboxStore } from "../stores/sandbox";

const auth = useAuthStore();
const fleet = useFleetStore();
const logs = useLogsStore();
const missions = useMissionsStore();
const sandbox = useSandboxStore();

// Same lifecycle as the other full pages: the drones for the names, the socket that keeps them, a sandbox
// for those who have one, stop on leaving. The logs themselves have no live feed.
onMounted(() => {
  void fleet.loadAll();
  fleet.startRealtime();
  if (auth.can("sandbox:use")) void sandbox.init();
  void logs.loadCommands(commandQuery.value);
});
onBeforeUnmount(() => {
  if (!auth.token) return;
  sandbox.leave();
  fleet.stopRealtime();
});
// The role can change under an open page (a 403 refreshes the user). The page stays and says so; the router
// guard still keeps the page from a fresh navigation.
const canRead = computed(() => auth.can("logs:read"));
const ROLE_LOST = "Your account can no longer read the logs";

const droneName = (id: string): string => fleet.drones.get(id)?.name ?? id;
const when = (iso: string | null): string => (iso ? formatTimestamp(iso) : DASH);

// ---- Tabs: the Commands tab is read at once, the Mission events tab the first time it is opened. ----
const TABS: { id: LogTab; label: string }[] = [
  { id: "commands", label: "Commands" },
  { id: "events", label: "Mission events" },
];
const tab = ref<LogTab>("commands");
let eventsOpened = false;
const tabButtons = ref<HTMLButtonElement[]>([]);

function select(next: LogTab): void {
  tab.value = next;
  if (next === "events" && !eventsOpened) {
    eventsOpened = true;
    void logs.loadEvents(eventQuery.value);
  }
}
function onTabKey(event: KeyboardEvent): void {
  const index = TABS.findIndex((t) => t.id === tab.value);
  const last = TABS.length - 1;
  const target =
    event.key === "ArrowRight" ? (index === last ? 0 : index + 1)
    : event.key === "ArrowLeft" ? (index === 0 ? last : index - 1)
    : event.key === "Home" ? 0
    : event.key === "End" ? last
    : -1;
  if (target < 0) return;
  event.preventDefault();
  select(TABS[target]!.id);
  void nextTick(() => tabButtons.value[target]?.focus());
}

// ---- Filters. Each tab keeps its own, and its loaded rows, while the other is open. ----
const cDrone = ref("");
const cType = ref("");
const cStatus = ref("");
const cFrom = ref("");
const cTo = ref("");
const commandQuery = computed<CommandQuery>(() => ({
  droneId: cDrone.value || undefined,
  type: (cType.value || undefined) as CommandType | undefined,
  status: (cStatus.value || undefined) as CommandStatus | undefined,
  since: toUtcIso(cFrom.value),
  until: toUtcIso(cTo.value),
}));

const eMissionDraft = ref("");
const eMission = ref("");
const eDrone = ref("");
const eKind = ref("");
const eFrom = ref("");
const eTo = ref("");
const missionInvalid = computed(() => eMissionDraft.value.trim() !== "" && !isUuid(eMissionDraft.value.trim()));
// Only an empty field or a whole id is a filter: a half-typed id would be a 400 from the server.
watch(eMissionDraft, (draft) => {
  const text = draft.trim();
  if (text === "" || isUuid(text)) eMission.value = text;
});
const eventQuery = computed<EventQuery>(() => ({
  missionId: eMission.value || undefined,
  droneId: eDrone.value || undefined,
  kind: (eKind.value || undefined) as MissionEventKind | undefined,
  since: toUtcIso(eFrom.value),
  until: toUtcIso(eTo.value),
}));

const RANGE_HINT = "From is after To: the list is not updated";
const commandRangeBackwards = computed(() => rangeIsBackwards(commandQuery.value.since, commandQuery.value.until));
const eventRangeBackwards = computed(() => rangeIsBackwards(eventQuery.value.since, eventQuery.value.until));

// A change of filter asks the server again from the first page (the store drops the answers of older filters).
// A range that runs backwards is not sent: the hint says so.
watch(commandQuery, (query) => {
  if (!commandRangeBackwards.value) void logs.loadCommands(query);
});
watch(eventQuery, (query) => {
  if (eventsOpened && !eventRangeBackwards.value) void logs.loadEvents(query);
});

function refresh(): void {
  if (tab.value === "commands" && !commandRangeBackwards.value) void logs.loadCommands(commandQuery.value);
  if (tab.value === "events" && !eventRangeBackwards.value) void logs.loadEvents(eventQuery.value);
}

const droneOptions = (held: readonly { drone_id: string }[], chosen: string) => {
  const ids = new Set<string>(fleet.drones.keys());
  for (const entry of held) ids.add(entry.drone_id);
  if (chosen) ids.add(chosen);
  return [{ value: "", label: "All drones" }, ...[...ids].sort().map((id) => ({ value: id, label: droneName(id) }))];
};
const commandDroneOptions = computed(() => droneOptions(logs.commands.items, cDrone.value));
const eventDroneOptions = computed(() => droneOptions(logs.events.items, eDrone.value));
const typeOptions = [{ value: "", label: "All types" }, ...COMMAND_TYPES.map((v) => ({ value: v, label: v }))];
const statusOptions = [{ value: "", label: "All statuses" }, ...COMMAND_STATUSES.map((v) => ({ value: v, label: v }))];
const kindOptions = [{ value: "", label: "All kinds" }, ...EVENT_KINDS.map((v) => ({ value: v, label: v }))];

// ---- Commands table ----
const requestedBy = (id: string): string => (id === auth.user?.id ? "you" : id);
const commandColumns = computed<Column<CommandLogEntry>[]>(() => [
  { key: "time", header: "Time", cell: (c) => formatTimestamp(c.created_at) },
  { key: "drone", header: "Drone", cell: (c) => droneName(c.drone_id) },
  { key: "type", header: "Type", cell: (c) => c.type },
  { key: "status", header: "Status" },
  { key: "duration", header: "Duration", cell: (c) => durationText(c.duration_ms) },
  { key: "requested", header: "Requested by", cell: (c) => requestedBy(c.requested_by) },
  { key: "mission", header: "Mission", cell: (c) => (c.mission_id ? c.mission_id : DASH) },
  ...(hasSeveralNamespaces(logs.commands.items) ? [{ key: "namespace", header: "Namespace", cell: (c: CommandLogEntry) => c.namespace }] : []),
  { key: "details", header: "Details" },
]);
const openCommands = ref(new Set<string>());

// ---- Mission events table ----
/** The mission's name; else, when the mission is held, "<drone> · N stops" as everywhere; else its id. */
const missionTitle = (event: MissionEventLogEntry): string => {
  if (event.mission_name) return event.mission_name;
  const held = missions.byId.get(event.mission_id);
  return held ? missions.titleOf(held) : event.mission_id;
};
const eventColumns = computed<Column<MissionEventLogEntry>[]>(() => [
  { key: "time", header: "Time", cell: (e) => formatTimestamp(e.ts) },
  { key: "mission", header: "Mission", cell: missionTitle },
  { key: "drone", header: "Drone", cell: (e) => droneName(e.drone_id) },
  { key: "kind", header: "Event", cell: (e) => e.kind },
  { key: "data", header: "Data", cell: (e) => dataSummary(e.data) },
  ...(hasSeveralNamespaces(logs.events.items) ? [{ key: "namespace", header: "Namespace", cell: (e: MissionEventLogEntry) => e.namespace }] : []),
  { key: "details", header: "Details" },
]);
const openEvents = ref(new Set<number>());

function toggleCommand(id: string): void {
  const next = new Set(openCommands.value);
  if (!next.delete(id)) next.add(id);
  openCommands.value = next;
}
function toggleEvent(id: number): void {
  const next = new Set(openEvents.value);
  if (!next.delete(id)) next.add(id);
  openEvents.value = next;
}

// ---- Load more: the focus goes back to the button, or to the first new row's Details button. ----
const heading = ref<HTMLHeadingElement | null>(null);
const moreCommandsButton = ref<InstanceType<typeof AppButton> | null>(null);
const moreEventsButton = ref<InstanceType<typeof AppButton> | null>(null);
async function loadMore(which: LogTab): Promise<void> {
  const feed = which === "commands" ? logs.commands : logs.events;
  const before = new Set<string | number>(feed.items.map((item) => item.id));
  await (which === "commands" ? logs.moreCommands(commandQuery.value) : logs.moreEvents(eventQuery.value));
  await nextTick();
  if (feed.cursor !== null || feed.moreFailed) {
    (which === "commands" ? moreCommandsButton : moreEventsButton).value?.$el.focus();
    return;
  }
  const first = feed.items.find((item) => !before.has(item.id));
  const button = first ? document.querySelector<HTMLElement>(`[data-testid="logs-${which}-details-${first.id}"]`) : null;
  (button ?? heading.value)?.focus();
}
</script>

<template>
  <div class="page">
    <main
      class="main"
      aria-labelledby="logs-page-heading"
    >
      <h1
        id="logs-page-heading"
        ref="heading"
        tabindex="-1"
      >
        Logs
      </h1>
      <div class="bar">
        <div
          role="tablist"
          aria-label="Logs"
          class="tabs"
          data-testid="logs-tabs"
          @keydown="onTabKey"
        >
          <button
            v-for="(t, index) in TABS"
            :id="`logs-tab-${t.id}`"
            :key="t.id"
            :ref="(el) => { if (el) tabButtons[index] = el as HTMLButtonElement }"
            type="button"
            role="tab"
            class="tab"
            :aria-selected="tab === t.id"
            :aria-controls="`logs-panel-${t.id}`"
            :tabindex="tab === t.id ? 0 : -1"
            :data-testid="`logs-tab-${t.id}`"
            @click="select(t.id)"
          >
            {{ t.label }}
          </button>
        </div>
        <AppButton
          v-if="canRead"
          size="sm"
          data-testid="logs-refresh"
          @click="refresh()"
        >
          Refresh
        </AppButton>
      </div>

      <!-- Both panels stay in the page (the other one hidden), so each keeps its filters, rows, sort and page. -->
      <section
        v-show="tab === 'commands'"
        id="logs-panel-commands"
        role="tabpanel"
        aria-labelledby="logs-tab-commands"
        tabindex="0"
        class="panel"
        data-testid="logs-panel-commands"
      >
        <p
          v-if="!canRead"
          class="muted"
          role="status"
          data-testid="logs-commands-role-lost"
        >
          {{ ROLE_LOST }}
        </p>
        <p
          v-else-if="logs.commands.forbidden"
          class="muted"
          role="status"
          data-testid="logs-commands-forbidden"
        >
          Not allowed
        </p>
        <template v-else>
          <DataTable
            :columns="commandColumns"
            :rows="logs.commands.items"
            :row-key="(c: CommandLogEntry) => c.id"
            caption="Commands"
            :loading="!logs.commands.loaded && !logs.commands.failed"
            :error="logs.commands.failed ? 'Could not load the commands' : ''"
            retryable
            :reset-on="logs.commands.key"
            empty-message="No commands"
            @retry="logs.loadCommands(commandQuery)"
          >
            <template #filters>
              <AppSelect
                id="logs-commands-drone"
                label="Drone"
                :model-value="cDrone"
                :options="commandDroneOptions"
                data-testid="logs-commands-filter-drone"
                @update:model-value="cDrone = $event"
              />
              <AppSelect
                id="logs-commands-type"
                label="Type"
                :model-value="cType"
                :options="typeOptions"
                data-testid="logs-commands-filter-type"
                @update:model-value="cType = $event"
              />
              <AppSelect
                id="logs-commands-status"
                label="Status"
                :model-value="cStatus"
                :options="statusOptions"
                data-testid="logs-commands-filter-status"
                @update:model-value="cStatus = $event"
              />
              <div class="field">
                <label for="logs-commands-from">From (UTC)</label>
                <input
                  id="logs-commands-from"
                  v-model.lazy="cFrom"
                  type="datetime-local"
                  class="input"
                  data-testid="logs-commands-filter-from"
                >
              </div>
              <div class="field">
                <label for="logs-commands-to">To (UTC, before)</label>
                <input
                  id="logs-commands-to"
                  v-model.lazy="cTo"
                  type="datetime-local"
                  class="input"
                  data-testid="logs-commands-filter-to"
                >
              </div>
              <p
                class="hint err"
                role="status"
                data-testid="logs-commands-range-hint"
              >
                {{ commandRangeBackwards ? RANGE_HINT : "" }}
              </p>
            </template>

            <template #cell-status="{ row }">
              <span class="chips">
                <StatusChip
                  :state="row.status"
                  :tone="STATUS_TONE[row.status]"
                />
                <StatusChip
                  v-if="row.late"
                  state="LATE"
                  text="Late reply"
                  tone="warn"
                />
              </span>
            </template>
            <template #cell-details="{ row }">
              <button
                type="button"
                class="toggle"
                :aria-expanded="openCommands.has(row.id)"
                :aria-controls="`logs-commands-detail-${row.id}`"
                :aria-label="`Details of ${row.type} to ${droneName(row.drone_id)} at ${formatTimestamp(row.created_at)}`"
                :data-testid="`logs-commands-details-${row.id}`"
                @click="toggleCommand(row.id)"
              >
                {{ openCommands.has(row.id) ? "Hide" : "Show" }}
              </button>
              <dl
                v-if="openCommands.has(row.id)"
                :id="`logs-commands-detail-${row.id}`"
                class="detail"
                :data-testid="`logs-commands-detail-${row.id}`"
              >
                <dt>Command id</dt>
                <dd>{{ row.id }}</dd>
                <template v-if="row.late">
                  <dt>Late</dt>
                  <dd>The reply came after the timeout</dd>
                </template>
                <dt>Correlation id</dt>
                <dd>{{ row.correlation_id }}</dd>
                <dt>NACK reason</dt>
                <dd>{{ row.nack_reason ?? DASH }}</dd>
                <dt>NACK detail</dt>
                <dd>{{ row.nack_detail ?? DASH }}</dd>
                <dt>Sent</dt>
                <dd>{{ when(row.sent_at) }}</dd>
                <dt>Replied</dt>
                <dd>{{ when(row.replied_at) }}</dd>
              </dl>
            </template>
          </DataTable>
          <p
            v-if="logs.commands.cursor !== null"
            class="more"
            role="status"
            data-testid="logs-commands-more"
          >
            {{ logs.commands.items.length }} commands shown, more exist.
            <AppButton
              ref="moreCommandsButton"
              size="sm"
              :loading="logs.commands.loadingMore"
              data-testid="logs-commands-load-more"
              @click="void loadMore('commands')"
            >
              Load more
            </AppButton>
          </p>
          <p
            v-if="logs.commands.moreFailed"
            class="err"
            role="alert"
          >
            Could not load more commands
          </p>
        </template>
      </section>

      <section
        v-show="tab === 'events'"
        id="logs-panel-events"
        role="tabpanel"
        aria-labelledby="logs-tab-events"
        tabindex="0"
        class="panel"
        data-testid="logs-panel-events"
      >
        <p
          v-if="!canRead"
          class="muted"
          role="status"
          data-testid="logs-events-role-lost"
        >
          {{ ROLE_LOST }}
        </p>
        <p
          v-else-if="logs.events.forbidden"
          class="muted"
          role="status"
          data-testid="logs-events-forbidden"
        >
          Not allowed
        </p>
        <template v-else>
          <DataTable
            :columns="eventColumns"
            :rows="logs.events.items"
            :row-key="(e: MissionEventLogEntry) => String(e.id)"
            caption="Mission events"
            :loading="!logs.events.loaded && !logs.events.failed"
            :error="logs.events.failed ? 'Could not load the mission events' : ''"
            retryable
            :reset-on="logs.events.key"
            empty-message="No mission events"
            @retry="logs.loadEvents(eventQuery)"
          >
            <template #filters>
              <div class="field">
                <label for="logs-events-mission">Mission id</label>
                <input
                  id="logs-events-mission"
                  v-model="eMissionDraft"
                  type="text"
                  class="input"
                  placeholder="Mission id (UUID)"
                  autocomplete="off"
                  :aria-invalid="missionInvalid ? 'true' : undefined"
                  aria-describedby="logs-events-mission-hint"
                  data-testid="logs-events-filter-mission"
                >
                <span
                  id="logs-events-mission-hint"
                  class="hint"
                  :class="{ err: missionInvalid }"
                  data-testid="logs-events-mission-hint"
                >{{ missionInvalid ? "Not a mission id: the filter is not applied yet" : "Paste a whole id to filter" }}</span>
              </div>
              <AppSelect
                id="logs-events-drone"
                label="Drone"
                :model-value="eDrone"
                :options="eventDroneOptions"
                data-testid="logs-events-filter-drone"
                @update:model-value="eDrone = $event"
              />
              <AppSelect
                id="logs-events-kind"
                label="Kind"
                :model-value="eKind"
                :options="kindOptions"
                data-testid="logs-events-filter-kind"
                @update:model-value="eKind = $event"
              />
              <div class="field">
                <label for="logs-events-from">From (UTC)</label>
                <input
                  id="logs-events-from"
                  v-model.lazy="eFrom"
                  type="datetime-local"
                  class="input"
                  data-testid="logs-events-filter-from"
                >
              </div>
              <div class="field">
                <label for="logs-events-to">To (UTC, before)</label>
                <input
                  id="logs-events-to"
                  v-model.lazy="eTo"
                  type="datetime-local"
                  class="input"
                  data-testid="logs-events-filter-to"
                >
              </div>
              <p
                class="hint err"
                role="status"
                data-testid="logs-events-range-hint"
              >
                {{ eventRangeBackwards ? RANGE_HINT : "" }}
              </p>
            </template>

            <template #cell-details="{ row }">
              <button
                type="button"
                class="toggle"
                :aria-expanded="openEvents.has(row.id)"
                :aria-controls="`logs-events-detail-${row.id}`"
                :aria-label="`Details of ${row.kind} on ${missionTitle(row)} at ${formatTimestamp(row.ts)}`"
                :data-testid="`logs-events-details-${row.id}`"
                @click="toggleEvent(row.id)"
              >
                {{ openEvents.has(row.id) ? "Hide" : "Show" }}
              </button>
              <dl
                v-if="openEvents.has(row.id)"
                :id="`logs-events-detail-${row.id}`"
                class="detail"
                :data-testid="`logs-events-detail-${row.id}`"
              >
                <dt>Mission id</dt>
                <dd>{{ row.mission_id }}</dd>
                <dt>Data</dt>
                <dd>{{ dataText(row.data) }}</dd>
              </dl>
            </template>
          </DataTable>
          <p
            v-if="logs.events.cursor !== null"
            class="more"
            role="status"
            data-testid="logs-events-more"
          >
            {{ logs.events.items.length }} events shown, more exist.
            <AppButton
              ref="moreEventsButton"
              size="sm"
              :loading="logs.events.loadingMore"
              data-testid="logs-events-load-more"
              @click="void loadMore('events')"
            >
              Load more
            </AppButton>
          </p>
          <p
            v-if="logs.events.moreFailed"
            class="err"
            role="alert"
          >
            Could not load more mission events
          </p>
        </template>
      </section>
    </main>
  </div>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px;
  flex: 1;
}
.main {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
h1 {
  margin: 0;
  font-size: var(--text-xl);
}
.bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.tabs {
  display: flex;
  gap: 4px;
}
.tab {
  font: inherit;
  font-weight: 600;
  padding: 5px 14px;
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  background: var(--panel);
  color: var(--muted);
  cursor: pointer;
}
.tab[aria-selected="true"] {
  color: var(--ink);
  background: var(--panel-2);
  box-shadow: inset 0 -2px 0 var(--accent);
}
.tab:focus-visible,
.toggle:focus-visible,
.panel:focus-visible,
.input:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.field label {
  font-size: var(--text-xs);
  color: var(--muted);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.input {
  height: 32px;
  min-width: 200px;
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  padding: 0 8px;
  font: inherit;
}
.hint {
  font-size: var(--text-xs);
  color: var(--muted);
}
.chips {
  display: inline-flex;
  gap: 6px;
  flex-wrap: wrap;
}
.toggle {
  font: inherit;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--accent);
  background: none;
  border: 1px solid var(--control-line);
  border-radius: var(--radius-sm);
  padding: 2px 8px;
  cursor: pointer;
}
.detail {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 2px 12px;
  margin: 8px 0 0;
  font-size: var(--text-xs);
}
.detail dt {
  color: var(--muted);
}
.detail dd {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
p {
  margin: 0;
}
.muted {
  color: var(--muted);
}
.err {
  color: var(--crit);
}
.more {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--muted);
}
</style>
