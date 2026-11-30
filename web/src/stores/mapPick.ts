import { defineStore } from "pinia";
import { computed, ref, shallowRef, watch } from "vue";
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

/** The route of a mission, or of one being planned, as the map draws it. */
export interface MapRoute {
  points: Point[];
  /** The waypoint the drone is flying to (an index into `points`), if any. */
  current: number | null;
}

/**
 * Picking points on the map. Three users share pick mode:
 * - the GoTo form: it starts and cancels it and reads the one picked point, the map draws the
 *   marker and reports the click;
 * - the New simulation dialog ("placing"): one start point per drone, all inside the demo area;
 * - the mission planner ("routing"): every click is one more waypoint, until the dispatcher ends it.
 * It also holds the mission route the map draws.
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
  /** Pick mode is adding waypoints to a mission. */
  const routing = ref(false);
  /** The last waypoint clicked. A new object per click, so the planner reacts to each one. */
  const waypoint = ref<Point | null>(null);
  const route = shallowRef<MapRoute | null>(null);
  /** The last click while placing was outside the demo area, which the server refuses. */
  const refused = ref(false);

  /** A target outside the demo area is accepted; the map only warns. The server decides. */
  const outsideArea = computed(() => target.value !== null && !inDemoArea(target.value));

  function start(): void {
    placing.value = false;
    routing.value = false;
    active.value = true;
  }

  function cancel(): void {
    active.value = false;
    routing.value = false;
    placing.value = false;
    refused.value = false;
  }

  function toggle(): void {
    if (active.value && !placing.value && !routing.value) cancel();
    else start();
  }

  function startRoute(): void {
    resetTarget();
    placing.value = false;
    refused.value = false;
    routing.value = true;
    active.value = true;
  }

  /** End adding waypoints. Another user's pick mode is left alone. */
  function endRoute(): void {
    if (routing.value) cancel();
  }

  function setRoute(next: MapRoute | null): void {
    route.value = next;
  }

  /** Place `count` start points from scratch. Placing ends by itself with the last one. */
  function startPlacing(count: number): void {
    resetTarget();
    positions.value = [];
    wanted.value = count;
    refused.value = false;
    routing.value = false;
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
    if (routing.value) {
      waypoint.value = { lat, lon };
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
    if (!placing.value) {
      active.value = false;
      routing.value = false;
    }
    picked.value = null;
    target.value = null;
  }

  function reset(): void {
    clearPositions();
    resetTarget();
    waypoint.value = null;
    route.value = null;
  }

  // Another drone is another target.
  watch(() => selection.selectedId, resetTarget);

  return {
    active,
    picked,
    target,
    outsideArea,
    placing,
    routing,
    waypoint,
    route,
    startRoute,
    endRoute,
    setRoute,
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
