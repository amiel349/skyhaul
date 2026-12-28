<script setup lang="ts">
// The socket's state in the header. Healthy is quiet (a dot and "Live"); a broken feed is one chip, once:
// "Reconnecting…" (warn), or "Offline, data may be stale" (crit) with the age of the last update.
import { computed } from "vue";
import { useAuthStore } from "../stores/auth";
import { useConnectionStore } from "../stores/connection";
import { useSandboxStore } from "../stores/sandbox";
import AppTooltip from "./AppTooltip.vue";
import RelTime from "./RelTime.vue";

const auth = useAuthStore();
const connection = useConnectionStore();
const sandbox = useSandboxStore();
// A visitor's feed is their simulation: with none running there is nothing to be live about.
const shown = computed(() => !auth.isVisitor || sandbox.sandbox?.state === "RUNNING");
const lastUpdate = computed(() =>
  connection.lastUpdateAt === null ? null : new Date(connection.lastUpdateAt).toISOString(),
);
const word = computed(() => (connection.status === "connecting" ? "Connecting…" : "Live"));
</script>

<template>
  <template v-if="shown">
    <span
      v-if="connection.status === 'reconnecting'"
      class="chip warn"
      role="status"
      data-testid="connection-badge"
      data-status="reconnecting"
    ><i aria-hidden="true" /><span class="word">Reconnecting…</span></span>
    <!-- Under 1440 px only "Offline" and the age show: the rest is in the text and the tooltip. -->
    <AppTooltip
      v-else-if="connection.status === 'offline'"
      class="offline-tip"
      text="Offline, data may be stale"
      testid="connection-tooltip"
    >
      <span
        class="chip crit"
        role="status"
        tabindex="0"
        data-testid="connection-badge"
        data-status="offline"
      ><i aria-hidden="true" /><span>Offline<span class="more">, data may be stale</span></span><span
        v-if="lastUpdate"
        class="age"
      ><span class="more">Last update </span><RelTime
        :iso="lastUpdate"
        :focusable="false"
      /></span></span>
    </AppTooltip>
    <span
      v-else
      class="quiet"
      data-testid="connection-badge"
      :data-status="connection.status"
    ><i aria-hidden="true" /><span class="word">{{ word }}</span></span>
  </template>
</template>

<style scoped>
.quiet,
.chip {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-xs);
  white-space: nowrap;
}
.quiet {
  color: var(--muted);
}
i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--muted);
  flex: none;
}
[data-status="live"] i {
  background: var(--ok);
}
.chip {
  height: 24px;
  padding: 0 var(--space-2);
  border-radius: var(--radius-sm);
}
.chip.warn {
  background: var(--tint-warn);
  color: var(--warn);
}
.chip.warn i {
  background: var(--warn);
}
.chip.crit {
  background: var(--tint-crit);
  color: var(--crit);
}
.chip.crit i {
  background: var(--crit);
}
.age {
  color: var(--muted);
}
@media (max-width: 479px) {
  .age,
  .chip.warn .word {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
}
/* Under 1440 px the offline sentence is "Offline" and the age: between 1100 and 1439 px the full one left an
   admin's header, with its six links, wider than the window (issue 245). The words stay in the chip's text
   for screen readers and in the tooltip. Wide, the chip says it all: no tooltip. */
@media (max-width: 1439px) {
  .more {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
}
@media (min-width: 1440px) {
  .offline-tip :deep(.tip) {
    display: none !important;
  }
}
@media (max-width: 999px) {
  .quiet .word {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
}
</style>
