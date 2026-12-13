<script setup lang="ts">
// The Logs page (admin only): the command history and the mission events of the fleet, newest first, read
// from the server with its filters and a cursor. Read-only, no live updates: Refresh reads the tab again.
// Gated by role here (the router and the nav); the server refuses everyone else with 403, shown as "Not allowed".
// Every cell is interpolated text, never HTML: names, details and event data come from drones and users.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { CommandLogEntry, CommandStatus, CommandType, MissionEventKind, MissionEventLogEntry } from "../api/types";
import { commandLabel, COMMAND_STATUS_LABEL } from "../commands/outcome";
import { eventText, MISSION_EVENT_LABEL } from "../components/missionView";
import AppButton from "../components/AppButton.vue";
import AppSelect from "../components/AppSelect.vue";
import AppTooltip from "../components/AppTooltip.vue";
import DataTable from "../components/DataTable.vue";
import type { Column } from "../components/dataTable";
import Disclosure from "../components/Disclosure.vue";
import EmptyState from "../components/EmptyState.vue";
import { formatTimestamp } from "../components/format";
import IconButton from "../components/IconButton.vue";
import RelTime from "../components/RelTime.vue";
import StatusChip from "../components/StatusChip.vue";
import {
  COMMAND_STATUSES,
  COMMAND_TYPES,
  DASH,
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
  if (auth.can("logs:read")) void missions.loadAll();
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
/** The table shows a relative time; this switch prints the UTC timestamp instead (the Logs page keeps it). */
const exactTime = ref(false);
const exactClock = (iso: string | null): string => (iso ? formatTimestamp(iso) : DASH);
const SHORT_ID = 8;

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
const cNamespace = ref("");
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
const eNamespace = ref("");
const missionChoices = computed(() =>
  [...missions.byId.values()]
    .map((mission) => ({ id: mission.id, title: missions.titleOf(mission) }))
    .sort((a, b) => a.title.localeCompare(b.title)),
);
const missionMatches = computed(() => {
  const text = eMissionDraft.value.trim().toLowerCase();
  if (text === "" || isUuid(text)) return [];
  return missionChoices.value.filter((mission) => mission.title.toLowerCase().includes(text)).slice(0, 8);
});
const missionInvalid = computed(() => {
  const text = eMissionDraft.value.trim();
  if (text === "" || isUuid(text) || missionMatches.value.length > 0) return false;
  return !missionChoices.value.some((mission) => mission.title.toLowerCase() === text.toLowerCase());
});
// An empty field, a whole id, or one exact title is a filter. Anything else clears it: a fragment would be
// a 400, and a prefix is not one mission. The clicked suggestion sets its own id after this runs.
watch(eMissionDraft, (draft) => {
  const text = draft.trim();
  if (isUuid(text)) {
    eMission.value = text;
    return;
  }
  const exact = missionChoices.value.filter((mission) => mission.title.toLowerCase() === text.toLowerCase());
  eMission.value = exact.length === 1 ? exact[0]!.id : "";
});
function pickMission(id: string, title: string): void {
  eMissionDraft.value = title;
  eMission.value = id;
}
const eventQuery = computed<EventQuery>(() => ({
  missionId: eMission.value || undefined,
  droneId: eDrone.value || undefined,
  kind: (eKind.value || undefined) as MissionEventKind | undefined,
  since: toUtcIso(eFrom.value),
  until: toUtcIso(eTo.value),
}));

const commandFiltersOn = computed(() => Boolean(cNamespace.value || Object.values(commandQuery.value).some(Boolean)));
const eventFiltersOn = computed(() => Boolean(eNamespace.value || eMission.value || Object.values(eventQuery.value).some(Boolean)));

function clearCommandFilters(): void {
  cDrone.value = "";
  cType.value = "";
  cStatus.value = "";
  cFrom.value = "";
  cTo.value = "";
  cNamespace.value = "";
}

function clearEventFilters(): void {
  eMissionDraft.value = "";
  eMission.value = "";
  eDrone.value = "";
  eKind.value = "";
  eFrom.value = "";
  eTo.value = "";
  eNamespace.value = "";
}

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
const typeOptions = [{ value: "", label: "All types" }, ...COMMAND_TYPES.map((v) => ({ value: v, label: commandLabel(v) }))];
const statusOptions = [{ value: "", label: "All statuses" }, ...COMMAND_STATUSES.map((v) => ({ value: v, label: COMMAND_STATUS_LABEL[v] }))];
const kindOptions = [{ value: "", label: "All kinds" }, ...EVENT_KINDS.map((v) => ({ value: v, label: MISSION_EVENT_LABEL[v] }))];
const namespaceOptions = (entries: readonly { namespace: string }[]) => {
  const names = [...new Set(entries.map((entry) => entry.namespace))].sort();
  return [{ value: "", label: "All namespaces" }, ...names.map((name) => ({ value: name, label: name }))];
};
const commandNamespaceOptions = computed(() => namespaceOptions(logs.commands.items));
const eventNamespaceOptions = computed(() => namespaceOptions(logs.events.items));
/** How many of the folded filters are set, so the button reads "More filters (2)". */
const extraCount = (from: string, to: string, namespace: string): number =>
  [from, to, namespace].filter((value) => value !== "").length;
const commandRows = computed(() =>
  cNamespace.value === "" ? logs.commands.items : logs.commands.items.filter((row) => row.namespace === cNamespace.value),
);
const eventRows = computed(() =>
  eNamespace.value === "" ? logs.events.items : logs.events.items.filter((row) => row.namespace === eNamespace.value),
);
// A filter that leaves one namespace removes the select. Drop a choice the loaded rows no longer contain,
// or the table stays empty with no control left to clear it.
watch(commandNamespaceOptions, (options) => {
  if (cNamespace.value !== "" && !options.some((option) => option.value === cNamespace.value)) cNamespace.value = "";
});
watch(eventNamespaceOptions, (options) => {
  if (eNamespace.value !== "" && !options.some((option) => option.value === eNamespace.value)) eNamespace.value = "";
});

// ---- Commands table ----
const requestedBy = (id: string): string => (id === auth.user?.id ? "you" : id);
/** A loaded mission's title; otherwise the first 8 characters, with the whole id for the tooltip. */
function missionText(id: string | null): { text: string; full: string } {
  if (!id) return { text: DASH, full: "" };
  const held = missions.byId.get(id);
  if (held) return { text: missions.titleOf(held), full: "" };
  return { text: id.slice(0, SHORT_ID), full: id };
}
const commandColumns = computed<Column<CommandLogEntry>[]>(() => [
  { key: "time", header: "Time", cell: (c) => (exactTime.value ? exactClock(c.created_at) : c.created_at) },
  { key: "drone", header: "Drone", cell: (c) => droneName(c.drone_id) },
  { key: "type", header: "Type", cell: (c) => commandLabel(c.type) },
  { key: "status", header: "Status" },
  { key: "duration", header: "Duration", cell: (c) => durationText(c.duration_ms) },
  { key: "requested", header: "Requested by", cell: (c) => requestedBy(c.requested_by) },
  { key: "mission", header: "Mission", cell: (c) => missionText(c.mission_id).text },
  ...(hasSeveralNamespaces(logs.commands.items) ? [{ key: "namespace", header: "Namespace", cell: (c: CommandLogEntry) => c.namespace }] : []),
  { key: "details", header: "Details" },
]);
const openCommands = ref(new Set<string>());

// ---- Mission events table ----
/** The event's own name, else a loaded mission's title, else a short id (the whole id is the tooltip). */
function eventMission(event: MissionEventLogEntry): { text: string; full: string } {
  if (event.mission_name) return { text: event.mission_name, full: "" };
  return missionText(event.mission_id);
}
const eventColumns = computed<Column<MissionEventLogEntry>[]>(() => [
  { key: "time", header: "Time", cell: (e) => (exactTime.value ? exactClock(e.ts) : e.ts) },
  { key: "mission", header: "Mission", cell: (e) => eventMission(e).text },
  { key: "drone", header: "Drone", cell: (e) => droneName(e.drone_id) },
  { key: "kind", header: "Event", cell: (e) => MISSION_EVENT_LABEL[e.kind] },
  { key: "data", header: "Summary", cell: eventText },
  ...(hasSeveralNamespaces(logs.events.items) ? [{ key: "namespace", header: "Namespace", cell: (e: MissionEventLogEntry) => e.namespace }] : []),
  { key: "details", header: "Details" },
]);
const openEvents = ref(new Set<number>());

const commandDetailsLabel = (row: CommandLogEntry): string =>
  `Details of ${commandLabel(row.type)} to ${droneName(row.drone_id)} at ${formatTimestamp(row.created_at)}`;
const eventDetailsLabel = (row: MissionEventLogEntry): string =>
  `Details of ${MISSION_EVENT_LABEL[row.kind]} on ${eventMission(row).text} at ${formatTimestamp(row.ts)}`;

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
        <div class="bar-actions">
          <label class="exact-switch">
            <input
              v-model="exactTime"
              type="checkbox"
              data-testid="logs-exact-time"
            >
            Exact time
          </label>
          <IconButton
            v-if="canRead"
            icon="refresh"
            label="Refresh"
            data-testid="logs-refresh"
            @click="refresh()"
          />
        </div>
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
        <EmptyState
          v-if="!canRead"
          icon="info"
          :text="ROLE_LOST"
          role="status"
          testid="logs-commands-role-lost"
        />
        <EmptyState
          v-else-if="logs.commands.forbidden"
          icon="alert"
          text="Not allowed to read the logs"
          role="status"
          testid="logs-commands-forbidden"
        />
        <template v-else>
          <DataTable
            :columns="commandColumns"
            :rows="commandRows"
            :row-key="(c: CommandLogEntry) => c.id"
            caption="Commands"
            :loading="!logs.commands.loaded && !logs.commands.failed"
            :error="logs.commands.failed ? 'Could not load the commands' : ''"
            retryable
            :reset-on="`${logs.commands.key}|${cNamespace}`"
            empty-message="No commands"
            @retry="logs.loadCommands(commandQuery)"
          >
            <template #empty>
              <EmptyState
                icon="info"
                :text="commandRangeBackwards ? 'The selected time range has not been applied' : commandFiltersOn ? 'No commands match these filters' : 'No commands have been sent in this workspace yet'"
              >
                <AppButton
                  v-if="commandFiltersOn"
                  size="sm"
                  @click="clearCommandFilters"
                >
                  Clear filters
                </AppButton>
              </EmptyState>
            </template>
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
              <Disclosure
                label="More filters"
                :count="extraCount(cFrom, cTo, cNamespace) || undefined"
                testid="logs-commands-more-filters"
              >
                <div class="more-filters">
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
                  <AppSelect
                    v-if="commandNamespaceOptions.length > 2"
                    id="logs-commands-namespace"
                    label="Namespace"
                    :model-value="cNamespace"
                    :options="commandNamespaceOptions"
                    data-testid="logs-commands-filter-namespace"
                    @update:model-value="cNamespace = $event"
                  />
                </div>
                <p
                  class="hint err"
                  role="status"
                  data-testid="logs-commands-range-hint"
                >
                  {{ commandRangeBackwards ? RANGE_HINT : "" }}
                </p>
              </Disclosure>
            </template>

            <template #cell-time="{ row }">
              <span
                v-if="exactTime"
                class="exact"
              >{{ exactClock(row.created_at) }}</span>
              <RelTime
                v-else
                :iso="row.created_at"
              />
            </template>
            <template #cell-mission="{ row }">
              <AppTooltip
                v-if="missionText(row.mission_id).full"
                :text="missionText(row.mission_id).full"
              >
                <template #default="{ id }">
                  <span
                    class="mono"
                    tabindex="0"
                    :aria-describedby="id"
                  >{{ missionText(row.mission_id).text }}</span>
                </template>
              </AppTooltip>
              <template v-else>
                {{ missionText(row.mission_id).text }}
              </template>
            </template>

            <template #cell-status="{ row }">
              <span class="chips">
                <StatusChip
                  :state="row.status"
                  :tone="STATUS_TONE[row.status]"
                  :text="COMMAND_STATUS_LABEL[row.status]"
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
              <IconButton
                icon="chevron"
                class="expander"
                :class="{ open: openCommands.has(row.id) }"
                :label="commandDetailsLabel(row)"
                :aria-expanded="openCommands.has(row.id)"
                :aria-controls="`logs-commands-detail-${row.id}`"
                :data-testid="`logs-commands-details-${row.id}`"
                @click="toggleCommand(row.id)"
              />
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
                <dt>Protocol</dt>
                <dd>{{ row.type }} · {{ row.status }}</dd>
                <dt>Correlation id</dt>
                <dd>{{ row.correlation_id }}</dd>
                <dt>Rejection code</dt>
                <dd>{{ row.nack_reason ?? DASH }}</dd>
                <dt>Rejection detail</dt>
                <dd>{{ row.nack_detail ?? DASH }}</dd>
                <dt>Sent</dt>
                <dd class="exact">
                  {{ exactClock(row.sent_at) }}
                </dd>
                <dt>Replied</dt>
                <dd class="exact">
                  {{ exactClock(row.replied_at) }}
                </dd>
              </dl>
            </template>
          </DataTable>
          <p
            v-if="logs.commands.cursor !== null"
            class="more"
            role="status"
            data-testid="logs-commands-more"
          >
            {{ commandRows.length }} commands shown, more exist.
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
        <EmptyState
          v-if="!canRead"
          icon="info"
          :text="ROLE_LOST"
          role="status"
          testid="logs-events-role-lost"
        />
        <EmptyState
          v-else-if="logs.events.forbidden"
          icon="alert"
          text="Not allowed to read the logs"
          role="status"
          testid="logs-events-forbidden"
        />
        <template v-else>
          <DataTable
            :columns="eventColumns"
            :rows="eventRows"
            :row-key="(e: MissionEventLogEntry) => String(e.id)"
            caption="Mission events"
            :loading="!logs.events.loaded && !logs.events.failed"
            :error="logs.events.failed ? 'Could not load the mission events' : ''"
            retryable
            :reset-on="`${logs.events.key}|${eNamespace}`"
            empty-message="No mission events"
            @retry="logs.loadEvents(eventQuery)"
          >
            <template #empty>
              <EmptyState
                icon="info"
                :text="eventRangeBackwards ? 'The selected time range has not been applied' : eventFiltersOn ? 'No mission events match these filters' : 'Mission activity will appear here when a mission is created or its state changes'"
              >
                <AppButton
                  v-if="eventFiltersOn"
                  size="sm"
                  @click="clearEventFilters"
                >
                  Clear filters
                </AppButton>
              </EmptyState>
            </template>
            <template #filters>
              <div class="field">
                <label for="logs-events-mission">Mission</label>
                <input
                  id="logs-events-mission"
                  v-model="eMissionDraft"
                  type="text"
                  class="input"
                  placeholder="Title or id"
                  autocomplete="off"
                  :aria-invalid="missionInvalid ? 'true' : undefined"
                  aria-describedby="logs-events-mission-hint"
                  data-testid="logs-events-filter-mission"
                >
                <div
                  v-if="missionMatches.length > 0"
                  class="matches"
                >
                  <AppButton
                    v-for="mission in missionMatches"
                    :key="mission.id"
                    variant="ghost"
                    size="sm"
                    @click="pickMission(mission.id, mission.title)"
                  >
                    {{ mission.title }}
                  </AppButton>
                </div>
                <span
                  id="logs-events-mission-hint"
                  class="hint"
                  :class="{ err: missionInvalid }"
                  data-testid="logs-events-mission-hint"
                >{{ missionInvalid ? "Not a mission id: the filter is not applied yet" : "Search by title, or paste a whole id" }}</span>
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
              <Disclosure
                label="More filters"
                :count="extraCount(eFrom, eTo, eNamespace) || undefined"
                testid="logs-events-more-filters"
              >
                <div class="more-filters">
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
                  <AppSelect
                    v-if="eventNamespaceOptions.length > 2"
                    id="logs-events-namespace"
                    label="Namespace"
                    :model-value="eNamespace"
                    :options="eventNamespaceOptions"
                    data-testid="logs-events-filter-namespace"
                    @update:model-value="eNamespace = $event"
                  />
                </div>
                <p
                  class="hint err"
                  role="status"
                  data-testid="logs-events-range-hint"
                >
                  {{ eventRangeBackwards ? RANGE_HINT : "" }}
                </p>
              </Disclosure>
            </template>

            <template #cell-time="{ row }">
              <span
                v-if="exactTime"
                class="exact"
              >{{ exactClock(row.ts) }}</span>
              <RelTime
                v-else
                :iso="row.ts"
              />
            </template>
            <template #cell-mission="{ row }">
              <AppTooltip
                v-if="eventMission(row).full"
                :text="eventMission(row).full"
              >
                <template #default="{ id }">
                  <span
                    class="mono"
                    tabindex="0"
                    :aria-describedby="id"
                  >{{ eventMission(row).text }}</span>
                </template>
              </AppTooltip>
              <template v-else>
                {{ eventMission(row).text }}
              </template>
            </template>

            <template #cell-details="{ row }">
              <IconButton
                icon="chevron"
                class="expander"
                :class="{ open: openEvents.has(row.id) }"
                :label="eventDetailsLabel(row)"
                :aria-expanded="openEvents.has(row.id)"
                :aria-controls="`logs-events-detail-${row.id}`"
                :data-testid="`logs-events-details-${row.id}`"
                @click="toggleEvent(row.id)"
              />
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
            {{ eventRows.length }} events shown, more exist.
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
  gap: var(--space-3);
  flex-wrap: wrap;
}
.bar-actions {
  display: inline-flex;
  align-items: center;
  gap: var(--space-3);
}
.exact-switch {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-sm);
  color: var(--ink);
}
.exact-switch input {
  accent-color: var(--accent);
}
.expander.open :deep(svg) {
  transform: rotate(180deg);
}
.more-filters {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
  margin-top: var(--space-2);
}
.matches {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-1);
}
.mono,
.exact {
  font-family: var(--font-mono);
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
