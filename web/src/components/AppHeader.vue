<script setup lang="ts">
// The top bar every page shares: brand, navigation and connection status on the left, the user menu on
// the right. A page puts its own controls (the chat button, the sandbox chip) in the default slot, which
// sits between the two.
import AppNav from "./AppNav.vue";
import ConnectionBadge from "./ConnectionBadge.vue";
import UserMenu from "./UserMenu.vue";

defineSlots<{
  /** Page specific controls, right-aligned, before the user menu. */
  default?(): unknown;
}>();
</script>

<template>
  <header
    class="topbar"
    data-testid="app-header"
  >
    <div class="brand">
      Sky<span>haul</span>
    </div>
    <AppNav />
    <ConnectionBadge />
    <div class="spacer" />
    <slot />
    <UserMenu />
  </header>
</template>

<style scoped>
.topbar {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  padding: 10px 14px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
.brand {
  font-weight: 600;
  font-size: var(--text-lg);
}
.brand span {
  color: var(--accent);
}
.spacer {
  flex: 1;
}
</style>
