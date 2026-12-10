<script setup lang="ts" generic="T extends string">
// A short choice between views or filters, one of them always on: "All | Lost", "Drone | Missions".
// One group of toggle buttons (`aria-pressed`), not two actions: the active one is tinted, not solid.
export interface SegmentOption<V extends string> {
  value: V;
  label: string;
  /** Goes to the button's `data-testid`. */
  testid?: string;
  disabled?: boolean;
}
defineProps<{
  modelValue: T;
  options: readonly SegmentOption<T>[];
  /** Names the group for screen readers: "Link filter", "Side panel". */
  label: string;
}>();
const emit = defineEmits<{ "update:modelValue": [value: T] }>();
</script>

<template>
  <div
    class="segmented"
    role="group"
    :aria-label="label"
  >
    <button
      v-for="option in options"
      :key="option.value"
      type="button"
      class="segment"
      :aria-pressed="modelValue === option.value ? 'true' : 'false'"
      :data-testid="option.testid"
      :disabled="option.disabled"
      @click="emit('update:modelValue', option.value)"
    >
      {{ option.label }}
    </button>
  </div>
</template>

<style scoped>
.segmented {
  display: inline-flex;
  padding: 2px;
  gap: 2px;
  background: var(--panel-2);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
}
.segment {
  position: relative;
  min-height: 24px;
  padding: 0 var(--space-3);
  font: inherit;
  font-size: var(--text-sm);
  color: var(--muted);
  background: transparent;
  border: 0;
  border-radius: var(--radius-sm);
  cursor: pointer;
}
.segment:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.segment:hover:not(:disabled) {
  background: var(--hover);
}
.segment[aria-pressed="true"] {
  color: var(--ink);
  font-weight: 600;
  background: var(--accent-soft);
}
.segment:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 1px;
}
/* A finger needs 44 px: the hit area grows past the box, the layout does not change. */
@media (pointer: coarse) {
  .segment::after {
    content: "";
    position: absolute;
    inset: -10px -2px;
  }
}
</style>
