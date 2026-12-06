<script setup lang="ts">
// The top-bar navigation between the full pages. Add a link here when its page exists.
import { computed } from "vue";
import { useRoute } from "vue-router";

const route = useRoute();

const LINKS = [
  { name: "fleet", label: "Map", testid: "nav-map", pages: ["fleet", "drone"] },
  { name: "drones", label: "Fleet", testid: "nav-fleet", pages: ["drones"] },
  { name: "missions", label: "Missions", testid: "nav-missions", pages: ["missions"] },
  { name: "alerts", label: "Alerts", testid: "nav-alerts", pages: ["alerts"] },
] as const;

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
      v-for="link in LINKS"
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
  border-radius: 6px;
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
