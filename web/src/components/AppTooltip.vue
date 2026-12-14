<script setup lang="ts">
import { ref } from "vue";
import { useTooltip } from "./useTooltip";

// A tooltip around any trigger: hover, keyboard focus, tap; Escape closes. For a button use AppButton's
// `reason` or IconButton's label, which carry their own.
const props = withDefaults(
  defineProps<{
    /** The tooltip text. Empty means no tooltip: the slot is rendered on its own. */
    text?: string;
    details?: string;
    testid?: string;
  }>(),
  { text: "", details: "", testid: "app-tooltip" },
);

defineSlots<{
  /** `id` goes on the trigger as `aria-describedby`, so screen readers read the text with it. */
  default(props: { id: string | undefined }): unknown;
}>();

const host = ref<HTMLElement | null>(null);
const { id, bubble, handlers } = useTooltip(host);
</script>

<template>
  <span
    v-if="props.text"
    ref="host"
    class="tip-host"
    v-on="handlers"
  >
    <slot :id="id" />
    <span
      :id="id"
      ref="bubble"
      popover="manual"
      class="tip"
      role="tooltip"
      :data-testid="testid"
    >{{ props.text }}<span
      v-if="props.details"
      class="tip-details"
    >{{ props.details }}</span></span>
  </span>
  <slot
    v-else
    :id="undefined"
  />
</template>

<style scoped>
.tip-host {
  position: relative;
  display: inline-flex;
}
.tip-details {
  display: block;
  color: var(--muted);
}
</style>
