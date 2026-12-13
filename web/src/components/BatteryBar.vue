<script setup lang="ts">
import { computed } from "vue";
import { batteryView } from "./status";

// `remainingS` adds the minutes of flight left after the percentage. `dimmed` quiets the bar: the last
// battery of a drone whose link is lost (the percentage stays in words, so nothing is lost for a reader).
const props = defineProps<{
  pct: number | null | undefined;
  remainingS?: number | null;
  dimmed?: boolean;
  /** The minutes left are the last ones reported, not live: they say so and are quieter (a lost link). */
  lastKnown?: boolean;
  testid?: string;
}>();
const view = computed(() => batteryView(props.pct));
const left = computed(() => {
  const seconds = props.remainingS;
  if (seconds == null || Number.isNaN(seconds) || props.pct == null) return "";
  const text = seconds < 60 ? "under 1 min left" : `${Math.round(seconds / 60)} min left`;
  return props.lastKnown ? `${text}, last known` : text;
});
</script>

<template>
  <span
    class="battery"
    :class="{ low: view.low, critical: view.critical, dim: dimmed }"
    :data-testid="testid"
    :data-low="view.low"
    :data-critical="view.critical"
  >
    <span class="level">
      <span
        class="bar"
        aria-hidden="true"
      ><i :style="{ width: `${view.width}%` }" /></span>
      <span class="text mono">{{ view.text }}</span>
    </span>
    <span
      v-if="left"
      class="left"
      :class="{ stale: lastKnown }"
    >{{ left }}</span>
  </span>
</template>

<style scoped>
.battery {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.level {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
}
.battery {
  flex-wrap: wrap;
}
.bar {
  flex: 0 1 70px;
  width: 70px;
  min-width: 24px;
  height: 6px;
  border-radius: var(--radius-sm);
  background: var(--line);
  overflow: hidden;
}
.bar i {
  display: block;
  height: 100%;
  background: var(--ok);
}
.low .bar {
  outline: 1px solid var(--warn);
}
.critical .bar {
  outline-color: var(--crit);
}
.low .bar i {
  background: repeating-linear-gradient(135deg, var(--warn) 0 4px, transparent 4px 6px);
}
.low .text {
  color: var(--warn);
  font-weight: 600;
}
.critical .bar i {
  background: repeating-linear-gradient(135deg, var(--crit) 0 4px, transparent 4px 6px);
}
.critical .text {
  color: var(--crit);
}
.dim .bar {
  opacity: 0.5;
}
.left {
  color: var(--muted);
  font-size: var(--text-xs);
  white-space: nowrap;
}
/* Quieter by style, not by opacity: faded text would fail the contrast rule in the light theme. */
.stale {
  font-style: italic;
}
.text {
  white-space: nowrap;
  font-family: var(--font-mono);
  font-size: var(--text-xs);
}
</style>
