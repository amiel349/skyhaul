<script setup lang="ts">
// The header's navigation between the full pages. Add a link here when its page exists. From 1000 px up the
// links sit in the bar; below that they fold into one ☰ menu. The Alerts link carries the open alert count.
import { computed, ref, useId } from "vue";
import { useRoute } from "vue-router";
import type { Permission } from "../auth/permissions";
import { useMediaQuery } from "../layout/useMediaQuery";
import { useAlertsStore } from "../stores/alerts";
import { useAuthStore } from "../stores/auth";
import { useSelectionStore } from "../stores/selection";
import IconButton from "./IconButton.vue";
import { usePopover } from "./usePopover";

const route = useRoute();
const auth = useAuthStore();
const alerts = useAlertsStore();
const selection = useSelectionStore();

const LINKS = [
  { name: "fleet", label: "Map", testid: "nav-map", pages: ["fleet", "drone"] },
  { name: "drones", label: "Fleet", testid: "nav-fleet", pages: ["drones"] },
  { name: "missions", label: "Missions", testid: "nav-missions", pages: ["missions"] },
  { name: "alerts", label: "Alerts", testid: "nav-alerts", pages: ["alerts"] },
  // Only for those who may read the logs (the server refuses the rest anyway).
  { name: "logs", label: "Logs", testid: "nav-logs", pages: ["logs"], permission: "logs:read" },
  // What users sent (issue 230); admin only too.
  { name: "feedback", label: "Feedback", testid: "nav-feedback", pages: ["feedback"], permission: "feedback:read" },
] as const satisfies readonly { name: string; label: string; testid: string; pages: readonly string[]; permission?: Permission }[];

const links = computed(() => LINKS.filter((link) => !("permission" in link) || auth.can(link.permission)));

// The map page is two routes (/ and /drones/:id), so "current" is decided here, not by the link.
const current = computed(() => LINKS.find((link) => (link.pages as readonly string[]).includes(String(route.name)))?.name);

/** Alerts that nobody has cleared yet. Zero until they were read once: a page that never loads them shows no count, not a wrong 0. */
const openAlerts = computed(() =>
  alerts.openLoaded ? [...alerts.byId.values()].filter((alert) => !alert.cleared_at).length : 0,
);
const countText = computed(() => (openAlerts.value > 99 ? "99+" : String(openAlerts.value)));

const wide = useMediaQuery("(min-width: 1000px)");
const root = ref<HTMLElement | null>(null);
const button = ref<InstanceType<typeof IconButton> | null>(null);
const popover = usePopover(root, () => button.value?.focus());
const menuId = useId();
const countId = useId();
</script>

<template>
  <div
    ref="root"
    class="nav-root"
    v-on="popover.handlers"
  >
    <IconButton
      v-if="!wide"
      ref="button"
      icon="menu"
      label="Menu"
      :tooltip="!popover.open.value"
      :aria-expanded="popover.open.value"
      :aria-controls="popover.open.value ? menuId : undefined"
      data-testid="nav-menu"
      @click="popover.toggle()"
    />
    <nav
      v-if="wide || popover.open.value"
      :id="menuId"
      aria-label="Main"
      class="nav"
      :class="{ pop: !wide }"
      data-testid="app-nav"
    >
      <RouterLink
        v-for="link in links"
        :key="link.name"
        v-slot="{ href, navigate }"
        :to="link.name === 'fleet' && selection.selectedId ? { name: 'drone', params: { id: selection.selectedId } } : { name: link.name }"
        custom
      >
        <a
          :href="href"
          class="link"
          :class="{ current: current === link.name }"
          :aria-current="current === link.name ? 'page' : undefined"
          :aria-describedby="link.name === 'alerts' && openAlerts > 0 ? countId : undefined"
          :data-testid="link.testid"
          @click="
            navigate($event);
            popover.close();
          "
        >{{ link.label }}<span
          v-if="link.name === 'alerts' && openAlerts > 0"
          class="count"
          aria-hidden="true"
          data-testid="nav-alerts-count"
        >{{ countText }}</span></a>
      </RouterLink>
      <span
        v-if="openAlerts > 0"
        :id="countId"
        class="sr"
      >{{ openAlerts }} open {{ openAlerts === 1 ? "alert" : "alerts" }}</span>
    </nav>
  </div>
</template>

<style scoped>
.nav-root {
  position: relative;
  display: flex;
  align-items: center;
}
.nav {
  display: flex;
  gap: var(--space-1);
}
.nav.pop {
  position: absolute;
  top: calc(100% + var(--space-2));
  left: 0;
  z-index: 2000;
  flex-direction: column;
  min-width: 200px;
  padding: var(--space-1);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
.link {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: 5px var(--space-3);
  border-radius: var(--radius-md);
  color: var(--muted);
  font-size: var(--text-sm);
  text-decoration: none;
  font-weight: 600;
}
.nav.pop .link {
  padding: var(--space-2) var(--space-3);
}
.link:hover {
  color: var(--ink);
  background: var(--hover);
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
.count {
  min-width: 18px;
  padding: 0 var(--space-1);
  border-radius: var(--radius-sm);
  background: var(--tint-crit);
  color: var(--crit);
  font-size: var(--text-xs);
  text-align: center;
}
.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
