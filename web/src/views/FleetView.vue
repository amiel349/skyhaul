<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import AlertList from "../components/AlertList.vue";
import AppButton from "../components/AppButton.vue";
import DronePanel from "../components/DronePanel.vue";
import FleetList from "../components/FleetList.vue";
import FirstActionCard from "../components/FirstActionCard.vue";
import FleetMap from "../components/FleetMap.vue";
import MissionPanel from "../components/MissionPanel.vue";
import PanelSplitter from "../components/PanelSplitter.vue";
import SandboxWelcome from "../components/SandboxWelcome.vue";
import SegmentedControl, { type SegmentOption } from "../components/SegmentedControl.vue";
import { ALERTS_MIN, DEFAULTS, useResizable } from "../layout/useResizable";
import { useAuthStore } from "../stores/auth";
import { useFirstActionStore } from "../stores/firstAction";
import { useFleetStore } from "../stores/fleet";
import { useMissionsStore } from "../stores/missions";
import { useMapPickStore } from "../stores/mapPick";
import { useSandboxStore } from "../stores/sandbox";
import { useSelectionStore } from "../stores/selection";

const auth = useAuthStore();
const fleet = useFleetStore();
const missions = useMissionsStore();
const selection = useSelectionStore();
const route = useRoute();
const router = useRouter();
const mapColumn = ref<HTMLElement | null>(null);
const tray = ref<InstanceType<typeof AlertList> | null>(null);
// A normal bar is 36 px inside the tray border. Longer text and Retry can wrap.
const headerHeight = ref(38);
const expanded = ref(false);
const resizedCompact = ref(false);
const trayReserve = computed(() => expanded.value ? Math.max(ALERTS_MIN, headerHeight.value + 72) : headerHeight.value);
const { sizes, limits, customMap, set, reset } = useResizable(mapColumn, trayReserve);
const mapHeight = computed(() => {
  const bounds = limits.value.map;
  if (!expanded.value && !resizedCompact.value) return bounds.max;
  const preferred = customMap.value
    ? sizes.map
    : Math.min(DEFAULTS.map, bounds.max - (220 - trayReserve.value));
  return Math.max(bounds.min, Math.min(bounds.max, preferred));
});
function resizeMap(height: number): void {
  resizedCompact.value = !expanded.value;
  tray.value?.showRows();
  set("map", height);
}
function resetMap(): void {
  resizedCompact.value = false;
  reset("map");
}
function trayExpanded(open: boolean): void {
  resizedCompact.value = false;
  expanded.value = open;
}
const sandbox = useSandboxStore();
const mapPick = useMapPickStore();

/** What the right column shows. The page, its socket and the map stay as they are. */
const SIDES: SegmentOption<"drone" | "missions">[] = [
  { value: "drone", label: "Drone", testid: "side-drone" },
  { value: "missions", label: "Missions", testid: "side-missions" },
];

// A visitor who has not started a simulation gets a welcome card over the map, the page around it.
// Not while start points are being picked, which needs the map. Every other state of the run shows in
// the header chip and the fleet list. Staff always see the fleet.
const firstAction = useFirstActionStore();
// The first-action card sits at the foot of the map; a map pick (its own Go to included) has the map to itself.
const showFirstAction = computed(() => firstAction.visible !== null && !mapPick.active);
/** After the card is closed, the keyboard stays where the card was: on the map. */
async function focusMap(): Promise<void> {
  await nextTick();
  mapColumn.value?.querySelector<HTMLElement>("[data-testid='fleet-map']")?.focus();
}
const showWelcome = computed(() => auth.isVisitor && sandbox.screen === "welcome" && !mapPick.placing);

// The URL and the selection follow each other: /drones/:id selects, selecting updates the URL.
const routeId = () => (typeof route.params.id === "string" ? route.params.id : null);
const linkError = ref("");
watch(
  () => [routeId(), route.query.mission, route.query.plan] as const,
  async ([id, missionId, plan], _, onCleanup) => {
    if (route.name !== "fleet" && route.name !== "drone") return;
    let current = true;
    onCleanup(() => { current = false; });
    if (plan || missionId) linkError.value = "";
    if (id) await selection.open(id);
    else if (selection.selectedId) selection.select(null);
    if (!current) return;

    if (plan === "new") {
      if (auth.can("mission:write")) {
        missions.close();
        selection.inspector = "missions";
        selection.plannerFocus = true;
      } else {
        linkError.value = "Your role cannot plan a mission.";
      }
    } else if (typeof missionId === "string") {
      if (!missions.byId.has(missionId)) await missions.fetchOne(missionId);
      if (!current) return;
      const mission = missions.byId.get(missionId);
      const owner = mission && fleet.drones.has(mission.drone_id) ? mission.drone_id : null;
      if (!mission || owner !== selection.selectedId) {
        linkError.value = "Could not open this mission on the map.";
      } else {
        selection.inspector = "missions";
        void missions.open(missionId);
      }
    }
    if (plan || missionId) void router.replace({ name: id ? "drone" : "fleet", params: id ? { id } : {} });
  },
  { immediate: true },
);
watch(
  () => selection.selectedId,
  (id) => {
    linkError.value = "";
    if (id && id !== routeId()) void router.push({ name: "drone", params: { id } });
    // Closed (deselected or removed) while the URL names a drone; an unknown id keeps its URL.
    else if (!id && routeId() && !selection.notFoundId) void router.replace({ name: "fleet" });
  },
);

onMounted(() => {
  firstAction.onMap = true;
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
  firstAction.onMap = false;
  selection.goToRequest = null; // a Go to that no form took must not start on the next visit
  // A New mission request the planner never took (the fleet had not loaded) must not take the focus later.
  selection.plannerFocus = false;
  if (!auth.token) return;
  sandbox.leave();
  mapPick.clearPositions();
  fleet.stopRealtime();
});
</script>

<template>
  <div class="page">
    <main
      class="grid"
      :style="{ '--fleet-w': sizes.fleet + 'px', '--panel-w': sizes.panel + 'px', '--map-h': mapHeight + 'px' }"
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
      <div
        ref="mapColumn"
        class="area-map"
      >
        <FleetMap />
        <div
          v-if="showWelcome"
          class="welcome"
        >
          <SandboxWelcome />
        </div>
        <div
          v-if="showFirstAction"
          class="first-action"
        >
          <FirstActionCard @closed="focusMap" />
        </div>
        <PanelSplitter
          :model-value="mapHeight"
          :min="limits.map.min"
          :max="limits.map.max"
          orientation="horizontal"
          label="Resize map and alerts"
          testid="splitter-map-alerts"
          @update:model-value="resizeMap($event)"
          @reset="resetMap"
        />
        <AlertList
          ref="tray"
          @expanded="trayExpanded"
          @header-height="headerHeight = $event"
        />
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
      <div class="side">
        <SegmentedControl
          v-model="selection.inspector"
          label="Side panel"
          :options="SIDES"
        />
        <div
          v-if="missions.saveNotice"
          class="save-notice"
          role="alert"
          data-testid="mission-save-notice"
        >
          <span>{{ missions.saveNotice.text }}</span>
          <AppButton
            variant="ghost"
            size="sm"
            data-testid="dismiss-mission-save-notice"
            @click="missions.saveNotice = null"
          >
            Dismiss
          </AppButton>
        </div>
        <p
          v-if="linkError"
          class="save-notice"
          role="alert"
        >
          {{ linkError }}
        </p>
        <MissionPanel v-if="selection.inspector === 'missions'" />
        <DronePanel v-else />
      </div>
    </main>
  </div>
</template>

<style scoped>
.save-notice {
  color: var(--crit);
  overflow-wrap: anywhere;
  padding: var(--space-2);
}
.page {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-3);
  flex: 1;
  min-height: 0;
}
.grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-3);
  min-width: 0;
}
.area-map {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  /* Stacked pages scroll. Keep room for a 240 px map, the divider and several alert rows. */
  height: max(492px, calc(100vh - 150px));
}
/* Phone: the map first, then its alerts bar, then the fleet and the inspector (the page scrolls). */
.area-map {
  order: 1;
}
.area-list {
  order: 2;
}
.side {
  order: 3;
}
/* The welcome sits in the middle of the map, over it; the list and the side panel stay usable. */
.area-map {
  position: relative;
}
.welcome {
  position: absolute;
  inset: 0 0 auto;
  z-index: 3;
  display: grid;
  place-items: center;
  height: var(--map-h);
  pointer-events: none;
}
.welcome > *,
.first-action > * {
  pointer-events: auto;
}
/* At the foot of the map, clear of the zoom buttons and the attribution; the map stays usable around it. */
.first-action {
  position: absolute;
  top: var(--map-h);
  left: 0;
  right: 0;
  z-index: 3;
  display: flex;
  justify-content: center;
  padding: 0 var(--space-3);
  transform: translateY(calc(-100% - var(--space-5)));
  pointer-events: none;
}
.area-map > :first-child {
  flex: none;
  height: var(--map-h);
}
.area-map > :last-child {
  flex: 1;
}
.split-v {
  display: none;
}
.side {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-width: 0;
}
.side > :first-child {
  align-self: flex-start;
}
/* Desktop: three columns, rail 260, map, inspector 340. Each column scrolls inside itself. */
@media (min-width: 1001px) and (min-height: 600px) {
  .grid {
    flex: 1;
    min-height: 0;
    gap: 0;
    grid-template-columns: var(--fleet-w) var(--space-3) minmax(0, 1fr) var(--space-3) var(--panel-w);
  }
  .area-map,
  .area-list,
  .side {
    order: 0;
  }
  .split-v {
    display: block;
  }
  .area-list {
    min-height: 0;
  }
  .area-map {
    contain: size;
    min-height: 372px;
    height: auto;
  }
  /* A long form, log or planner scrolls inside the column; the map does not move away. */
  .side {
    overflow-y: auto;
    min-height: 0;
  }
  .side > * {
    flex: none;
  }
}
</style>
