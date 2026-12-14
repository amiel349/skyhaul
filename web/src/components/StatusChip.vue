<script setup lang="ts">
import { computed } from "vue";
import AppIcon, { type IconName } from "./AppIcon.vue";
import { humanize } from "./format";
import type { Tone } from "./status";

// A status in words, with a dot and a 10% tint (skill ui-design). Sentence case. The enum the word
// stands for stays in `data-state` (and the tooltip), so tests and tools read it instead of the text.
const props = defineProps<{
  /** The enum or key: "ACTIVE", "LOST". Goes to `data-state`. */
  state: string;
  tone: Tone;
  /** The word shown. Defaults to the state in sentence case ("TAKING_OFF" is "Taking off"). */
  text?: string;
  testid?: string;
  icon?: IconName;
}>();

const label = computed(() => props.text ?? humanize(props.state));
</script>

<template>
  <span
    class="chip"
    :class="tone"
    :data-tone="tone"
    :data-state="state"
    :title="state"
    :data-testid="testid"
  ><AppIcon
    v-if="icon"
    :name="icon"
    :size="16"
  /><span
    v-else
    class="dot"
    aria-hidden="true"
  />{{ label }}<slot /></span>
</template>

<style scoped>
.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 20px;
  padding: 0 var(--space-2);
  font-size: var(--text-xs);
  line-height: 1;
  color: var(--muted);
  background: var(--hover);
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  white-space: nowrap;
}
.dot {
  width: 6px;
  height: 6px;
  background: currentColor;
  border-radius: 50%;
}
.ok {
  color: var(--ok);
  background: var(--tint-ok);
}
.warn {
  color: var(--warn);
  background: var(--tint-warn);
}
.accent {
  color: var(--accent);
  background: var(--tint-accent);
}
/* Dashed outline: a lost link or a failure does not rely on colour alone. */
.crit {
  color: var(--crit);
  background: var(--tint-crit);
  border-color: var(--crit);
  border-style: dashed;
}
</style>
