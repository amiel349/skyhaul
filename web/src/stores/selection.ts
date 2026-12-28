import { defineStore } from "pinia";
import { ref, shallowReactive, shallowRef, watch } from "vue";
import type { DirectCommandType } from "../api/types";
import type { FieldName } from "../commands/payload";
import { useFleetStore } from "./fleet";

export interface CommandDraft {
  type: DirectCommandType;
  values: Partial<Record<FieldName, string>>;
}

export interface MissionDraft {
  name: string;
  stops: { lat: string; lon: string; altitude_m: string }[];
}

/** Which drone the dispatcher is looking at; the list, the map and the panel all read it. */
export const useSelectionStore = defineStore("selection", () => {
  const fleet = useFleetStore();
  const selectedId = ref<string | null>(null);
  // In-memory context for the signed-in map session.
  const viewport = shallowRef<{ lat: number; lon: number; zoom: number } | null>(null);
  const inspector = ref<"drone" | "missions">("drone");
  const commandDrafts = shallowReactive(new Map<string, CommandDraft>());
  const missionDrafts = shallowReactive(new Map<string, MissionDraft>());
  /** The map keeps the selected drone centred. Off whenever the selection changes. */
  const follow = ref(false);
  /** Why the panel is closed, when it did not close by the dispatcher's choice. */
  const notice = ref<string | null>(null);
  /** The id from the URL that the API does not know (404). */
  const notFoundId = ref<string | null>(null);
  // A direct click or a later URL supersedes a load, even when the same id is opened again.
  let intent = 0;

  /**
   * A one-time "bring this drone into view" for the map, set by a pick in the fleet list (#285).
   * A new object each time, so picking the same drone again centres again; any other selection clears it.
   */
  const centreRequest = shallowRef<{ id: string } | null>(null);
  /**
   * A one-time "bring the planner into view and give it the keyboard", set by a New mission link. The
   * planner takes it and clears it; opening the Missions tab by hand does not set it, so focus stays put.
   */
  const plannerFocus = ref(false);
  /**
   * A one-time "open Go to with map pick for this drone" from outside the drone panel (the first-action card).
   * The panel's command form takes it and clears it, so the flow is the form's own.
   */
  const goToRequest = ref<string | null>(null);

  function select(id: string | null, { centre = false }: { centre?: boolean } = {}): void {
    intent++;
    if (id !== selectedId.value) follow.value = false;
    selectedId.value = id;
    notice.value = null;
    notFoundId.value = null;
    centreRequest.value = centre && id !== null ? { id } : null;
  }

  function setFollow(on: boolean): void {
    follow.value = on && selectedId.value !== null;
  }

  /** Select a drone by id from the URL; load it first if the list does not have it yet. */
  async function open(id: string): Promise<void> {
    const request = ++intent;
    if (selectedId.value === id) return;
    if (!fleet.drones.has(id)) {
      const result = await fleet.loadOne(id);
      if (request !== intent) return;
      if (result !== "ok") {
        select(null);
        if (result === "not_found") notFoundId.value = id;
        else notice.value = "Could not load the drone";
        return;
      }
    }
    select(id);
  }

  /** Back to nothing selected (sign-out); also drops any open request still in flight. */
  function reset(): void {
    select(null);
    viewport.value = null;
    inspector.value = "drone";
    plannerFocus.value = false;
    goToRequest.value = null;
    commandDrafts.clear();
    missionDrafts.clear();
  }

  // A request the planner never took (the fleet was still loading) ends when the dispatcher leaves the
  // Missions tab: opening it by hand later must not take the focus.
  watch(inspector, (tab) => {
    if (tab !== "missions") plannerFocus.value = false;
  });

  // A selected drone that is removed is deselected. One that only loses its position stays selected.
  watch(
    () => fleet.list,
    () => {
      for (const drafts of [commandDrafts, missionDrafts]) {
        for (const id of drafts.keys()) if (!fleet.drones.has(id)) drafts.delete(id);
      }
      if (!selectedId.value) return;
      const id = selectedId.value;
      if (!fleet.drones.has(id)) {
        select(null);
        notice.value = `Drone ${id} was removed`;
      }
    },
  );

  return { selectedId, follow, centreRequest, plannerFocus, goToRequest, viewport, inspector, commandDrafts, missionDrafts, notice, notFoundId, select, setFollow, open, reset };
});
