<script setup lang="ts">
// The top-bar navigation between the full pages. Add a link here when its page exists.
import { computed } from "vue";
import { useRoute } from "vue-router";
import type { Permission } from "../auth/permissions";
import { useAuthStore } from "../stores/auth";

const route = useRoute();
const auth = useAuthStore();

const LINKS = [
  { name: "fleet", label: "Map", testid: "nav-map", pages: ["fleet", "drone"] },
  { name: "drones", label: "Fleet", testid: "nav-fleet", pages: ["drones"] },
  { name: "missions", label: "Missions", testid: "nav-missions", pages: ["missions"] },
  { name: "alerts", label: "Alerts", testid: "nav-alerts", pages: ["alerts"] },
  // Only for those who may read the logs (the server refuses the rest anyway).
  { name: "logs", label: "Logs", testid: "nav-logs", pages: ["logs"], permission: "logs:read" },
] as const satisfies readonly { name: string; label: string; testid: string; pages: readonly string[]; permission?: Permission }[];

const links = computed(() => LINKS.filter((link) => !("permission" in link) || auth.can(link.permission)));

// The map page is two routes (/ and /drones/:id), so "current" is decided here, not by the link.
const current = computed(() => LINKS.find((link) => (link.pages as readonly string[]).includes(String(route.name)))?.name);
</script>

<template>
  <nav
    aria-label="Main"
    class="nav"
    data-testid="app-nav"
  >
    <RouterLink
      v-for="link in links"
      :key="link.name"
      v-slot="{ href, navigate }"
      :to="{ name: link.name }"
      custom
    >
      <a
        :href="href"
        class="link"
        :class="{ current: current === link.name }"
        :aria-current="current === link.name ? 'page' : undefined"
        :data-testid="link.testid"
        @click="navigate"
      >{{ link.label }}</a>
    </RouterLink>
  </nav>
</template>

<style scoped>
.nav {
  display: flex;
  gap: 4px;
}
.link {
  padding: 5px 12px;
  border-radius: var(--radius-md);
  color: var(--muted);
  text-decoration: none;
  font-weight: 600;
}
.link:hover {
  color: var(--ink);
}
.link.current {
  color: var(--ink);
  background: var(--panel-2);
  box-shadow: inset 0 -2px 0 var(--accent);
}
.link:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
</style>
