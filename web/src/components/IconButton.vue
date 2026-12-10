<script setup lang="ts">
import { ref } from "vue";
import AppIcon, { type IconName } from "./AppIcon.vue";
import { useTooltip } from "./useTooltip";

// A 28 px square button with an icon and no visible text. The label is its accessible name and its tooltip.
defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    icon: IconName;
    /** The accessible name and the tooltip text. Say what it does: "Close", "More actions for Drone 3". */
    label: string;
    type?: "button" | "submit" | "reset";
    disabled?: boolean;
    /** Switch the tooltip off while something else explains the button (an open menu). */
    tooltip?: boolean;
  }>(),
  { type: "button", disabled: false, tooltip: true },
);
const emit = defineEmits<{ click: [event: MouseEvent] }>();

const button = ref<HTMLButtonElement | null>(null);
const tip = useTooltip(button, () => props.tooltip && !props.disabled);
defineExpose({ focus: (): void => button.value?.focus() });
</script>

<template>
  <button
    v-bind="$attrs"
    ref="button"
    :type="type"
    class="icon-btn"
    :aria-label="label"
    :disabled="disabled"
    v-on="tip.handlers"
    @click="emit('click', $event)"
  >
    <AppIcon :name="icon" />
    <span
      :id="tip.id"
      :ref="tip.bubble"
      popover="manual"
      class="tip"
      aria-hidden="true"
    >{{ label }}</span>
  </button>
</template>

<style scoped>
.icon-btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  padding: 0;
  color: var(--muted);
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  cursor: pointer;
}
.icon-btn:hover:not(:disabled),
.icon-btn[aria-expanded="true"],
.icon-btn[aria-pressed="true"] {
  color: var(--ink);
  background: var(--hover);
}
.icon-btn:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
.icon-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
@media (pointer: coarse) {
  .icon-btn::after {
    content: "";
    position: absolute;
    inset: -8px;
  }
}
</style>
