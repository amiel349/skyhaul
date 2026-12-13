<script setup lang="ts">
// The compact log under the command form: the last five commands, each one line (type, outcome, how long ago).
// The payload and the exact time open under the row; the full history is on the Logs page (admin).
import { computed, reactive, watch } from "vue";
import type { Command } from "../api/types";
import { commandLabel, COMMAND_STATUS_LABEL, rejectionReason } from "../commands/outcome";
import { STATUS_TONE } from "../logs/view";
import { useAuthStore } from "../stores/auth";
import { useCommandsStore } from "../stores/commands";
import { formatExact } from "./format";
import AppIcon from "./AppIcon.vue";
import RelTime from "./RelTime.vue";
import StatusChip from "./StatusChip.vue";

const props = defineProps<{ droneId: string }>();

const SHOWN = 5;
const auth = useAuthStore();
const commands = useCommandsStore();
const rows = computed(() => commands.forDrone(props.droneId).slice(0, SHOWN));
const loadError = computed(() => commands.loadError.get(props.droneId) ?? null);
const canSeeLogs = computed(() => auth.can("logs:read"));
/** The rows that are open, by command id. */
const open = reactive(new Set<string>());

// The history loads when the drone's detail opens (and when another drone is opened).
watch(
  () => props.droneId,
  (id) => {
    open.clear();
    void commands.load(id);
  },
  { immediate: true },
);

function toggle(id: string): void {
  if (open.has(id)) open.delete(id);
  else open.add(id);
}

// Names, details and reasons are untrusted drone text: always interpolated, never HTML.
// A list (the waypoints of START_MISSION) is summarised by its size, an object is shown as compact
// JSON; String() would print "[object Object]" for both.
const formatValue = (value: unknown): string => {
  if (Array.isArray(value)) return `${value.length} ${value.length === 1 ? "item" : "items"}`;
  if (typeof value === "object" && value !== null) return JSON.stringify(value);
  return String(value);
};
const payloadText = (command: Command): string =>
  Object.entries(command.payload)
    .map(([key, value]) => `${key} ${formatValue(value)}`)
    .join(", ");
const exactTime = (command: Command): string => {
  const exact = formatExact(command.created_at);
  return exact ? `${exact.utc} · local ${exact.local}` : "";
};
</script>

<template>
  <p
    v-if="loadError"
    class="note err"
    role="alert"
    data-testid="command-log-error"
  >
    {{ loadError }}
  </p>
  <p
    v-if="rows.length === 0 && !loadError"
    class="note"
    data-testid="command-log-empty"
  >
    No commands yet
  </p>
  <ul
    v-if="rows.length > 0"
    class="list"
    aria-label="Commands of this drone"
    data-testid="command-list"
  >
    <li
      v-for="command in rows"
      :key="command.id"
      class="item"
      :data-testid="`command-row-${command.id}`"
    >
      <button
        type="button"
        class="line"
        :aria-expanded="open.has(command.id)"
        :aria-controls="`command-detail-${command.id}`"
        :data-testid="`command-toggle-${command.id}`"
        @click="toggle(command.id)"
      >
        <AppIcon
          name="chevron"
          class="chev"
          :class="{ open: open.has(command.id) }"
        />
        <strong
          class="type"
          :data-testid="`command-type-${command.id}`"
        >{{ commandLabel(command.type) }}</strong>
        <StatusChip
          :state="command.status"
          :text="COMMAND_STATUS_LABEL[command.status]"
          :tone="STATUS_TONE[command.status]"
          :testid="`command-status-${command.id}`"
        />
        <StatusChip
          v-if="command.late"
          state="LATE"
          tone="warn"
          text="Late reply"
          :testid="`command-late-${command.id}`"
        />
        <RelTime
          class="when"
          :iso="command.created_at"
          :focusable="false"
        />
      </button>
      <!-- Why it went wrong, without opening the row. -->
      <p
        v-if="command.status === 'NACKED'"
        class="why"
        :data-testid="`command-nack-${command.id}`"
      >
        <span :data-testid="`command-nack-reason-${command.id}`">{{ rejectionReason(command.nack_reason) }}</span>
      </p>
      <p
        v-if="command.status === 'TIMED_OUT'"
        class="why"
        :data-testid="`command-timeout-${command.id}`"
      >
        No reply from drone
      </p>
      <p
        v-if="command.status === 'FAILED'"
        class="why"
        :data-testid="`command-failed-${command.id}`"
      >
        Not sent to the drone
      </p>
      <div
        v-if="open.has(command.id)"
        :id="`command-detail-${command.id}`"
        class="detail"
      >
        <div class="mono">
          {{ command.type }} · {{ command.status }}{{ command.nack_reason ? ` · ${command.nack_reason}` : "" }}
        </div>
        <div
          v-if="payloadText(command)"
          class="mono"
          :data-testid="`command-payload-${command.id}`"
        >
          {{ payloadText(command) }}
        </div>
        <div
          v-if="command.nack_detail"
          :data-testid="`command-nack-detail-${command.id}`"
        >
          {{ command.nack_detail }}
        </div>
        <div
          class="mono"
          :data-testid="`command-time-${command.id}`"
        >
          {{ exactTime(command) }}
        </div>
      </div>
    </li>
  </ul>
  <p
    v-if="canSeeLogs && rows.length > 0"
    class="all"
  >
    <RouterLink
      :to="{ name: 'logs' }"
      data-testid="command-see-all"
    >
      See all in Logs
    </RouterLink>
  </p>
</template>

<style scoped>
.note,
.all {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--muted);
}
.err,
.why {
  color: var(--crit);
}
.all a {
  color: var(--accent);
}
.all a:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.list {
  list-style: none;
  margin: 0 0 var(--space-2);
  padding: 0;
  display: flex;
  flex-direction: column;
}
.item {
  display: flex;
  flex-direction: column;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.item:last-child {
  border-bottom: 0;
}
.line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
  min-height: 32px;
  padding: 0 var(--space-1);
  font: inherit;
  font-size: var(--text-sm);
  color: var(--ink);
  text-align: left;
  background: transparent;
  border: 0;
  border-radius: var(--radius-md);
  cursor: pointer;
}
.line:hover {
  background: var(--hover);
}
.line:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: -2px;
}
.type {
  font-weight: 600;
}
.when {
  margin-left: auto;
  font-size: var(--text-xs);
  color: var(--muted);
}
.chev {
  color: var(--muted);
  transform: rotate(-90deg);
}
.chev.open {
  transform: none;
}
.why {
  margin: 0 0 var(--space-1) var(--space-5);
  font-size: var(--text-xs);
}
.detail {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  padding: 0 var(--space-1) var(--space-2) var(--space-5);
  font-size: var(--text-xs);
  color: var(--muted);
}
.mono {
  font-family: var(--font-mono);
}
</style>
