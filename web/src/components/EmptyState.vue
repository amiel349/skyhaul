<script setup lang="ts">
import AppIcon, { type IconName } from "./AppIcon.vue";

// An empty panel: an icon, one line, and the action that fixes it where there is one (default slot).
withDefaults(defineProps<{ text: string; icon?: IconName; testid?: string }>(), {
  icon: "info",
  testid: "empty-state",
});
</script>

<template>
  <div
    class="empty"
    :data-testid="testid"
  >
    <AppIcon
      :name="icon"
      :size="20"
    />
    <p class="line">
      {{ text }}
    </p>
    <div
      v-if="$slots.default"
      class="action"
    >
      <slot />
    </div>
  </div>
</template>

<style scoped>
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-5) var(--space-4);
  color: var(--muted);
  text-align: center;
}
.line {
  margin: 0;
  font-size: var(--text-sm);
}
.action {
  margin-top: var(--space-1);
}
</style>
