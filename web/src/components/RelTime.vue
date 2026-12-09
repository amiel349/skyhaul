<script setup lang="ts">
import { computed } from "vue";
import { formatAgo, formatExact, NO_DATA } from "./format";
import AppTooltip from "./AppTooltip.vue";
import { useNow } from "./useNow";

// The only way to show a time in a cell or a row (skill ui-design): the age in words, and the exact
// time in UTC and local in a tooltip (hover, focus, tap) that screen readers read as well.
const props = withDefaults(
  defineProps<{
    iso: string | null | undefined;
    /** Put it in the tab order so a keyboard user can reach the tooltip. Turn it off inside a button or link. */
    focusable?: boolean;
    testid?: string;
  }>(),
  { focusable: true, testid: undefined },
);

const now = useNow();
const text = computed(() => formatAgo(props.iso, now.value));
const exact = computed(() => formatExact(props.iso));
const tooltip = computed(() => (exact.value ? `${exact.value.utc} · local ${exact.value.local}` : ""));
</script>

<template>
  <AppTooltip :text="tooltip">
    <template #default="{ id }">
      <time
        class="rel-time"
        :datetime="exact ? iso ?? undefined : undefined"
        :tabindex="exact && focusable ? 0 : undefined"
        :aria-describedby="id"
        :data-testid="testid"
      >{{ exact ? text : NO_DATA }}</time>
    </template>
  </AppTooltip>
</template>

<style scoped>
.rel-time {
  white-space: nowrap;
  border-radius: var(--radius-sm);
}
.rel-time[tabindex]:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
</style>
