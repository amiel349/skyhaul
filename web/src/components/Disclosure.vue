<script setup lang="ts">
import { ref, useId, watch } from "vue";
import AppIcon from "./AppIcon.vue";

// A section that folds: demo tools, rare filters, drone details. The button says what is inside.
const props = withDefaults(
  defineProps<{
    label: string;
    /** Opens it on first render. The parent can also bind `v-model:open`. */
    open?: boolean;
    /** A count after the label, for example the filters in use: "More filters (2)". */
    count?: number;
    testid?: string;
  }>(),
  { open: false, count: undefined, testid: "disclosure" },
);
const emit = defineEmits<{ "update:open": [open: boolean] }>();

const panelId = useId();
const isOpen = ref(props.open);
watch(() => props.open, (open) => (isOpen.value = open));

function toggle(): void {
  isOpen.value = !isOpen.value;
  emit("update:open", isOpen.value);
}
</script>

<template>
  <div
    class="disclosure"
    :data-testid="testid"
  >
    <button
      type="button"
      class="toggle"
      :aria-expanded="isOpen"
      :aria-controls="panelId"
      :data-testid="`${testid}-toggle`"
      @click="toggle"
    >
      <AppIcon
        name="chevron"
        class="chev"
        :class="{ open: isOpen }"
      />
      <span>{{ label }}<template v-if="count !== undefined"> ({{ count }})</template></span>
    </button>
    <div
      v-show="isOpen"
      :id="panelId"
      class="panel"
      :data-testid="`${testid}-panel`"
    >
      <slot />
    </div>
  </div>
</template>

<style scoped>
.toggle {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
  height: 28px;
  padding: 0 var(--space-2) 0 var(--space-1);
  font: inherit;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink);
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  cursor: pointer;
}
.toggle:hover {
  background: var(--hover);
}
.toggle:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.chev {
  transform: rotate(-90deg);
  transition: transform 0.12s;
}
.chev.open {
  transform: none;
}
.panel {
  padding-top: var(--space-2);
}
@media (prefers-reduced-motion: reduce) {
  .chev {
    transition: none;
  }
}
</style>
