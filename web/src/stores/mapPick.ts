import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";
import area from "../../../contracts/geo/demo-area.v1.json";
import { useSelectionStore } from "./selection";

export interface Point {
  lat: number;
  lon: number;
}

/** Whether a point is inside the demo area (contracts/geo/demo-area.v1.json). */
export function inDemoArea({ lat, lon }: Point): boolean {
  const b = area.bounds;
  return lat >= b.lat_min && lat <= b.lat_max && lon >= b.lon_min && lon <= b.lon_max;
}

/**
 * Picking points on the map. Two users share pick mode:
 * - the GoTo form: it starts and cancels it and reads the one picked point, the map draws the
 *   marker and reports the click;
 * - the New simulation dialog ("placing"): one start point per drone, all inside the demo area.
 */
export const useMapPickStore = defineStore("mapPick", () => {
  const selection = useSelectionStore();
  /** Pick mode: the next click on the map is the target. */
  const active = ref(false);
  /** The last clicked point. A new object per click, so the form reacts to each one. */
  const picked = ref<Point | null>(null);
  /** The marker to draw: the picked point, then whatever valid point the form holds. */
  const target = ref<Point | null>(null);
  /** Pick mode is placing the start points of a new simulation. */
  const placing = ref(false);
  /** The start points placed so far, in drone order. */
  const positions = ref<Point[]>([]);
  const wanted = ref(0);
  /** The last click while placing was outside the demo area, which the server refuses. */
  const refused = ref(false);

  /** A target outside the demo area is accepted; the map only warns. The server decides. */
  const outsideArea = computed(() => target.value !== null && !inDemoArea(target.value));

  function start(): void {
    placing.value = false;
    active.value = true;
  }

  function cancel(): void {
    active.value = false;
    placing.value = false;
    refused.value = false;
  }

  function toggle(): void {
    if (active.value && !placing.value) cancel();
    else start();
  }

  /** Place `count` start points from scratch. Placing ends by itself with the last one. */
  function startPlacing(count: number): void {
    resetTarget();
    positions.value = [];
    wanted.value = count;
    refused.value = false;
    placing.value = true;
    active.value = true;
  }

  function clearPositions(): void {
    if (placing.value) cancel();
    positions.value = [];
    wanted.value = 0;
  }

  /** A click on the map. Not wrapped or clamped: a longitude past 180 fails the form's range check. */
  function pick(lat: number, lon: number): void {
    if (placing.value) {
      refused.value = !inDemoArea({ lat, lon });
      if (refused.value) return;
      positions.value = [...positions.value, { lat, lon }];
      if (positions.value.length >= wanted.value) cancel();
      return;
    }
    picked.value = { lat, lon };
    target.value = { lat, lon };
    active.value = false;
  }

  /** The marker follows what the form holds; null removes it. */
  function setTarget(point: Point | null): void {
    target.value = point;
  }

  /** Forget the GoTo target and end its pick mode. Placing start points is left alone. */
  function resetTarget(): void {
    if (!placing.value) active.value = false;
    picked.value = null;
    target.value = null;
  }

  function reset(): void {
    clearPositions();
    resetTarget();
  }

  // Another drone is another target.
  watch(() => selection.selectedId, resetTarget);

  return {
    active,
    picked,
    target,
    outsideArea,
    placing,
    positions,
    wanted,
    refused,
    start,
    cancel,
    toggle,
    startPlacing,
    clearPositions,
    pick,
    setTarget,
    resetTarget,
    reset,
  };
});
