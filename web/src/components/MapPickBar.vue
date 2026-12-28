<script setup lang="ts">
// The one bar every pick mode on the map uses (skill ui-design): what is being picked, how many so far,
// Use map centre (the keyboard way to place a point), and Done or Cancel. Pick modes: the GoTo target, the
// waypoints of a mission, the start points of a new simulation and SkyhaulAI's Pick on map.
// It also says when the GoTo target lies outside the demo area. Esc ends any pick mode.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useMapPickStore } from "../stores/mapPick";
import AppButton from "./AppButton.vue";

const emit = defineEmits<{
  /** Pick the point at the middle of the map. The map knows where that is. */
  "use-centre": [];
}>();

const mapPick = useMapPickStore();
const bar = ref<HTMLElement | null>(null);

const what = computed(() => {
  if (mapPick.routing) return "Add waypoints";
  if (mapPick.placing) return "Place start points";
  if (mapPick.pinning) return "Pick a point for SkyhaulAI";
  return "Pick the target";
});
/** Where the count stands: the waypoints so far, "drone 2 of 5" while placing. Nothing for a single point. */
const count = computed(() => {
  if (mapPick.routing) {
    const n = mapPick.route?.points.length ?? 0;
    return `${n} ${n === 1 ? "waypoint" : "waypoints"}`;
  }
  if (mapPick.placing) return `Drone ${Math.min(mapPick.positions.length + 1, mapPick.wanted)} of ${mapPick.wanted}`;
  return "";
});
/** Waypoints are ended with Done; every other pick mode is called off with Cancel. */
const finishes = computed(() => mapPick.routing);
const showRefused = computed(() => (mapPick.placing || mapPick.pinning) && mapPick.refused);

function onEscape(event: KeyboardEvent): void {
  if (event.key === "Escape") mapPick.cancel();
}
// Placing opened from a dialog that stepped aside: the keyboard goes to the bar's first button.
async function focusFirst(): Promise<void> {
  await nextTick();
  bar.value?.querySelector("button")?.focus();
}
watch(
  () => mapPick.active,
  (on) => {
    if (on) window.addEventListener("keydown", onEscape);
    else window.removeEventListener("keydown", onEscape);
  },
);
watch(() => mapPick.placing, (on) => on && void focusFirst(), { flush: "post" });
watch(
  () => mapPick.active && mapPick.focusCancel,
  async (on) => {
    if (!on) return;
    mapPick.focusCancel = false;
    await nextTick();
    bar.value?.querySelector<HTMLElement>("[data-testid='map-pick-cancel']")?.focus();
  },
  { flush: "post" },
);
onMounted(() => {
  if (mapPick.active) window.addEventListener("keydown", onEscape);
  if (mapPick.placing) void focusFirst();
});
onBeforeUnmount(() => window.removeEventListener("keydown", onEscape));
</script>

<template>
  <div class="pick">
    <div
      v-if="mapPick.active"
      ref="bar"
      class="bar"
      role="group"
      aria-label="Pick on map"
      data-testid="map-pick-bar"
    >
      <span
        class="what"
        role="status"
        data-testid="map-pick-what"
      >
        <strong>{{ what }}</strong>
        <span
          v-if="count"
          class="count"
          data-testid="map-pick-count"
        >{{ count }}</span>
        <span class="hint">Click the map. Esc {{ finishes ? "finishes" : "cancels" }}.</span>
      </span>
      <AppButton
        size="sm"
        data-testid="map-pick-centre"
        @click="emit('use-centre')"
      >
        Use map centre
      </AppButton>
      <AppButton
        v-if="finishes"
        size="sm"
        variant="primary"
        data-testid="map-pick-done"
        @click="mapPick.endRoute()"
      >
        Done
      </AppButton>
      <AppButton
        v-else
        size="sm"
        data-testid="map-pick-cancel"
        @click="mapPick.cancel()"
      >
        Cancel
      </AppButton>
    </div>
    <p
      v-if="showRefused"
      class="note warn"
      role="alert"
      data-testid="map-place-refused"
    >
      Pick a point inside the demo area
    </p>
    <p
      v-if="mapPick.outsideArea"
      class="note warn"
      role="status"
      data-testid="map-target-outside-area"
    >
      Outside the demo area, the drone may refuse it
    </p>
  </div>
</template>

<style scoped>
.pick {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-2);
  pointer-events: none;
}
.bar,
.note {
  margin: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: var(--space-2) var(--space-3);
  padding: var(--space-2) var(--space-3);
  font-size: var(--text-sm);
  color: var(--ink);
  background: var(--panel);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-pop);
  pointer-events: auto;
}
.what {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: var(--space-1) var(--space-2);
}
.count {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--muted);
}
.hint {
  font-size: var(--text-xs);
  color: var(--muted);
}
.note {
  font-size: var(--text-xs);
}
.warn {
  color: var(--warn);
  border-color: var(--warn);
}
</style>
