<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import AlertList from "../components/AlertList.vue";
import AppNav from "../components/AppNav.vue";
import AppButton from "../components/AppButton.vue";
import ChatPanel from "../components/ChatPanel.vue";
import ConnectionBadge from "../components/ConnectionBadge.vue";
import DronePanel from "../components/DronePanel.vue";
import FleetList from "../components/FleetList.vue";
import FleetMap from "../components/FleetMap.vue";
import IdleBanner from "../components/IdleBanner.vue";
import MissionPanel from "../components/MissionPanel.vue";
import PanelSplitter from "../components/PanelSplitter.vue";
import SandboxChip from "../components/SandboxChip.vue";
import SandboxScreen from "../components/SandboxScreen.vue";
import TryThis from "../components/TryThis.vue";
import UserMenu from "../components/UserMenu.vue";
import { useResizable } from "../layout/useResizable";
import { useChatStore } from "../stores/chat";
import { useAuthStore } from "../stores/auth";
import { useFleetStore } from "../stores/fleet";
import { useMapPickStore } from "../stores/mapPick";
import { useSandboxStore } from "../stores/sandbox";
import { useSelectionStore } from "../stores/selection";

const auth = useAuthStore();
const fleet = useFleetStore();
const selection = useSelectionStore();
const route = useRoute();
const router = useRouter();
const { sizes, limits, set, reset } = useResizable();
const sandbox = useSandboxStore();
const mapPick = useMapPickStore();

const chat = useChatStore();
const chatOpen = ref(false);
const chatLauncher = ref<InstanceType<typeof AppButton> | null>(null);
const chatNamespace = computed(() =>
  auth.can("sandbox:use") && sandbox.sandbox?.state === "RUNNING" ? sandbox.sandbox.namespace : null,
);

// Conversations and pending requests belong to one account and one running simulation.
watch(
  [() => auth.user?.id, chatNamespace],
  () => {
    chatOpen.value = false;
    chat.reset();
  },
  { flush: "sync" },
);

async function closeChat(): Promise<void> {
  chatOpen.value = false;
  await nextTick();
  chatLauncher.value?.$el.focus();
}

/** What the right column shows. The page, its socket and the map stay as they are. */
const side = ref<"drone" | "missions">("drone");
const SIDES = [
  { id: "drone", label: "Drone view" },
  { id: "missions", label: "Missions" },
] as const;

// A visitor's fleet is their simulation: without a running one, a screen takes its place. Not while
// start points are being picked, which needs the map. Staff always see the fleet.
const showScreen = computed(() => auth.isVisitor && sandbox.screen !== null && !mapPick.placing);

// The URL and the selection follow each other: /drones/:id selects, selecting updates the URL.
const routeId = () => (typeof route.params.id === "string" ? route.params.id : null);
watch(
  routeId,
  (id) => {
    if (id) void selection.open(id);
    else if (selection.selectedId) selection.select(null);
  },
  { immediate: true },
);
watch(
  () => selection.selectedId,
  (id) => {
    if (id && id !== routeId()) void router.push({ name: "drone", params: { id } });
    // Closed (deselected or removed) while the URL names a drone; an unknown id keeps its URL.
    else if (!id && routeId() && !selection.notFoundId) void router.replace({ name: "fleet" });
  },
);

onMounted(() => {
  void fleet.loadAll();
  fleet.startRealtime();
});

// Another account can take over this page (a refresh after signing in elsewhere in this browser): the
// stores are emptied then, so the fleet is read again.
watch(
  () => auth.user?.id,
  (id, before) => {
    if (id && before) void fleet.loadAll();
  },
);

// Visitors and admins have a simulation of their own. Also runs when the user or the role changes.
watch(
  () => [auth.user?.id, auth.can("sandbox:use")] as const,
  ([, allowed]) => {
    if (allowed) void sandbox.init();
  },
  { immediate: true },
);

// Leaving the page (logout already did it too) must not keep a socket open, a poll running or pick mode on.
onBeforeUnmount(() => {
  chat.reset();
  if (!auth.token) return;
  sandbox.leave();
  mapPick.clearPositions();
  fleet.stopRealtime();
});
</script>

<template>
  <div class="page">
    <header class="topbar">
      <div class="brand">
        Sky<span>haul</span>
      </div>
      <AppNav />
      <ConnectionBadge />
      <div class="spacer" />
      <AppButton
        v-if="auth.can('sandbox:use')"
        ref="chatLauncher"
        data-testid="chat-open"
        :aria-expanded="chatOpen"
        :aria-controls="chatOpen ? 'skyhaul-chat-panel' : undefined"
        @click="chatOpen = !chatOpen"
      >
        Ask SkyhaulAI
      </AppButton>
      <SandboxChip />
      <UserMenu />
    </header>
    <ChatPanel
      v-if="auth.can('sandbox:use') && chatOpen"
      :available="chatNamespace !== null"
      @close="closeChat"
    />
    <!-- Both show only for the owner of a running simulation. -->
    <IdleBanner />
    <TryThis />
    <SandboxScreen v-if="showScreen" />
    <p
      v-else-if="fleet.loaded.failed"
      role="alert"
      class="msg"
      data-testid="fleet-error"
    >
      Could not load the drones
    </p>
    <p
      v-else-if="fleet.loaded.done && fleet.list.length === 0"
      class="msg"
      role="status"
      data-testid="fleet-empty"
    >
      No drones yet
    </p>
    <main
      v-if="!showScreen"
      class="grid"
      :style="{ '--fleet-w': sizes.fleet + 'px', '--panel-w': sizes.panel + 'px', '--map-h': sizes.map + 'px' }"
    >
      <FleetList class="area-list" />
      <PanelSplitter
        class="split-v"
        :model-value="sizes.fleet"
        :min="limits.fleet.min"
        :max="limits.fleet.max"
        orientation="vertical"
        label="Resize fleet list"
        testid="splitter-fleet-map"
        @update:model-value="set('fleet', $event)"
        @reset="reset('fleet')"
      />
      <div class="area-map">
        <FleetMap />
        <PanelSplitter
          :model-value="sizes.map"
          :min="limits.map.min"
          :max="limits.map.max"
          orientation="horizontal"
          label="Resize map and alerts"
          testid="splitter-map-alerts"
          @update:model-value="set('map', $event)"
          @reset="reset('map')"
        />
        <AlertList />
      </div>
      <PanelSplitter
        class="split-v"
        :model-value="sizes.panel"
        :min="limits.panel.min"
        :max="limits.panel.max"
        orientation="vertical"
        invert
        label="Resize drone panel"
        testid="splitter-map-panel"
        @update:model-value="set('panel', $event)"
        @reset="reset('panel')"
      />
      <div
        class="side"
        :class="{ scrolls: side === 'missions' }"
      >
        <div
          class="switch"
          role="group"
          aria-label="Side panel"
        >
          <AppButton
            v-for="option in SIDES"
            :key="option.id"
            size="sm"
            :variant="side === option.id ? 'primary' : 'secondary'"
            :aria-pressed="side === option.id ? 'true' : 'false'"
            :data-testid="`side-${option.id}`"
            @click="side = option.id"
          >
            {{ option.label }}
          </AppButton>
        </div>
        <MissionPanel v-if="side === 'missions'" />
        <DronePanel v-else />
      </div>
    </main>
  </div>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px;
  min-height: 100vh;
}
.topbar {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  padding: 10px 14px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 8px;
}
.brand {
  font-weight: 600;
  font-size: 16px;
}
.brand span {
  color: var(--accent);
}
.spacer {
  flex: 1;
}
.msg {
  margin: 0;
  color: var(--muted);
}
.grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  min-width: 0;
}
.area-map {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}
.area-map > :first-child {
  flex: none;
  height: var(--map-h);
}
.split-v {
  display: none;
}
.side {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.switch {
  display: flex;
  gap: 6px;
}
/* Phone: one column, the list above the map (document order). Desktop: three columns. */
@media (min-width: 1001px) {
  .page {
    height: 100vh;
  }
  .grid {
    flex: 1;
    min-height: 0;
    gap: 0;
    grid-template-columns: var(--fleet-w) 12px minmax(0, 1fr) 12px var(--panel-w);
  }
  .split-v {
    display: block;
  }
  .area-list {
    overflow-y: auto;
    min-height: 0;
  }
  /* A long planner or timeline scrolls inside the column; the map does not move away. */
  .side.scrolls {
    overflow-y: auto;
    min-height: 0;
  }
  .side.scrolls > * {
    flex: none;
  }
}
</style>
