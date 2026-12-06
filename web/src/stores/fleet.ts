import { defineStore } from "pinia";
import { computed, markRaw, shallowReactive } from "vue";
import { api } from "../api/client";
import type { Drone, DroneLiveState, DroneStateEvent } from "../api/types";
import { closeFleetSocket, openFleetSocket, reconnectFleetSocket } from "../realtime/socket";
import { useAlertsStore } from "./alerts";
import { useAuthStore } from "./auth";
import { useChatStore } from "./chat";
import { useCommandsStore } from "./commands";
import { useConnectionStore } from "./connection";
import { useMissionsStore } from "./missions";
import { namespaceOf, retiredNamespaces } from "./namespace";
import { useSandboxStore } from "./sandbox";
import { useSelectionStore } from "./selection";
import { recordPoint, type Trail } from "./trail";

/** A drone as the map needs it; `name` falls back to the id until the registry answers. */
export interface FleetDrone {
  id: string;
  name: string;
  state: DroneLiveState | null;
  /** Missing until the registry answers. */
  home?: Drone["home"];
}

/** `rateLimited`: the server said 429. `retryAfterS` is its Retry-After, when it sent one. */
export type DeleteResult =
  | { ok: true }
  | { ok: false; message: string; rateLimited?: boolean; retryAfterS?: number };

/** How long after the server closed or refused the socket it is opened again. */
const REJOIN_MS = 1000;

function stamp(state: DroneLiveState | null): number {
  const ts = state?.ts ? Date.parse(state.ts) : NaN;
  return Number.isNaN(ts) ? -Infinity : ts;
}

export const useFleetStore = defineStore("fleet", () => {
  const drones = shallowReactive(new Map<string, FleetDrone>());
  const loaded = shallowReactive({ done: false, failed: false });
  // Sorted by id, so a state change or a new drone never makes the list order jump.
  const list = computed(() => [...drones.values()].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)));
  // Not reactive on purpose: every change comes with a change to `drones`, which is what the map watches.
  const trails = markRaw(new Map<string, Trail>());
  /** Deletions in flight and the last failure of each, for the rows that show them. */
  const removing = shallowReactive(new Set<string>());
  const removeError = shallowReactive(new Map<string, string>());
  /** Deleted ids, kept for the session: a late drone.state or an old answer must not bring one back (ids are never reused). */
  const tombstones = new Set<string>();
  let hasConnected = false;
  const retired = retiredNamespaces();
  let rejoinTimer: ReturnType<typeof setTimeout> | undefined;

  function recordTrail({ drone_id, state }: DroneStateEvent): void {
    if (state.position) recordPoint(trails, drone_id, state.position);
  }

  /** Keep a state only if it is not older than the stored one (events may arrive out of order). */
  function applyState(event: DroneStateEvent): void {
    if (retired.holds(event.drone_id) || tombstones.has(event.drone_id)) return;
    const known = drones.get(event.drone_id);
    if (!known) {
      recordTrail(event);
      drones.set(event.drone_id, { id: event.drone_id, name: event.drone_id, state: event.state });
      void fetchName(event.drone_id);
      return;
    }
    if (stamp(event.state) < stamp(known.state)) return;
    recordTrail(event);
    drones.set(known.id, { ...known, state: event.state });
  }

  async function fetchName(id: string): Promise<void> {
    try {
      const { data } = await api.GET("/drones/{drone_id}", { params: { path: { drone_id: id } } });
      const current = drones.get(id);
      if (data && current) drones.set(id, { ...current, name: data.name, home: data.home });
    } catch {
      // The marker already shows the id; a missing name is not worth an error.
    }
  }

  /** Load one drone that is not in the list yet (a deep link). */
  async function loadOne(id: string): Promise<"ok" | "not_found" | "error"> {
    try {
      const { data, response } = await api.GET("/drones/{drone_id}", { params: { path: { drone_id: id } } });
      if (!data) return response.status === 404 ? "not_found" : "error";
      if (retired.holds(id) || tombstones.has(id)) return "not_found";
      const kept = drones.get(id)?.state ?? null;
      const state = stamp(kept) > stamp(data.state) ? kept : data.state;
      drones.set(id, { id: data.id, name: data.name, home: data.home, state });
      return "ok";
    } catch {
      return "error";
    }
  }

  /** REST is the source of truth: replace our state with the server's, following next_cursor. */
  async function loadAll(): Promise<void> {
    const items: Drone[] = [];
    let cursor: string | undefined;
    try {
      do {
        const { data } = await api.GET("/drones", { params: { query: { limit: 200, cursor } } });
        if (!data) {
          loaded.failed = true;
          return;
        }
        items.push(...data.items);
        cursor = data.next_cursor ?? undefined;
      } while (cursor);
    } catch {
      loaded.failed = true;
      return;
    }
    const previous = new Map(drones);
    drones.clear();
    for (const item of items) {
      if (retired.holds(item.id) || tombstones.has(item.id)) continue;
      const kept = previous.get(item.id)?.state ?? null;
      // An event that already arrived may be newer than the page.
      const state = stamp(kept) > stamp(item.state) ? kept : item.state;
      drones.set(item.id, { id: item.id, name: item.name, home: item.home, state });
    }
    for (const id of trails.keys()) if (!drones.has(id)) trails.delete(id); // removed drones
    loaded.done = true;
    loaded.failed = false;
  }

  /** Take a drone out of the list (it was deleted); a drone the server still knows comes back with the next load. */
  function forget(id: string): void {
    tombstones.add(id);
    drones.delete(id);
    trails.delete(id);
    removeError.delete(id);
  }

  /**
   * Soft-delete a drone (needs drone:admin; the server decides). The row leaves only once the server
   * agreed. A 404 means it is already gone: that is the outcome asked for.
   */
  async function remove(id: string): Promise<DeleteResult> {
    removeError.delete(id);
    removing.add(id);
    let failure: DeleteResult & { ok: false };
    try {
      const { response, error } = await api.DELETE("/drones/{drone_id}", { params: { path: { drone_id: id } } });
      if (response.ok || response.status === 404) {
        forget(id);
        return { ok: true };
      }
      if (response.status === 429) {
        const wait = Number(response.headers.get("Retry-After"));
        const retryAfterS = Number.isFinite(wait) && wait > 0 ? wait : undefined;
        failure = {
          ok: false,
          message: retryAfterS ? `Too many requests, wait ${retryAfterS} s` : "Too many requests, try again shortly",
          rateLimited: true,
          retryAfterS,
        };
      } else {
        // 409 is the server explaining a conflict (for example a live mission): its words help.
        const general = "Could not delete the drone";
        const message = response.status === 403 ? "Not allowed" : response.status === 409 ? (error?.detail ?? general) : general;
        failure = { ok: false, message };
      }
    } catch {
      failure = { ok: false, message: "Could not reach the server" };
    } finally {
      removing.delete(id);
    }
    if (drones.has(id)) removeError.set(id, failure.message);
    return failure;
  }

  /** socket.io gave up (the server closed the socket or refused it): connect again shortly. */
  function rejoin(): void {
    clearTimeout(rejoinTimer);
    rejoinTimer = setTimeout(reconnectFleetSocket, REJOIN_MS);
  }

  function startRealtime(): void {
    const auth = useAuthStore();
    const connection = useConnectionStore();
    const sandbox = useSandboxStore();
    hasConnected = false;
    connection.set("connecting");
    openFleetSocket(() => auth.token, {
      onConnect: () => {
        clearTimeout(rejoinTimer); // already back
        connection.set("live");
        // A visitor's socket may connect only after the page loaded (the sandbox came later).
        if (hasConnected || auth.isVisitor) {
          // Events sent while we were away are gone: REST is the source of truth.
          void loadAll();
          void useAlertsStore().refetch();
          void useMissionsStore().refetch();
        }
        if (auth.can("sandbox:use") && sandbox.sandbox?.state === "RUNNING") {
          void useChatStore().reloadPendingCommands();
        }
        // The role may have changed while we were away (issue 44).
        if (hasConnected) void auth.refreshUser();
        if (auth.can("sandbox:use") && sandbox.available) void sandbox.refresh();
        hasConnected = true;
      },
      onDisconnect: (reason) => {
        connection.set("reconnecting");
        // The server closes a visitor's socket when their sandbox changes namespace.
        if (reason === "io server disconnect" && auth.isVisitor) rejoin();
      },
      onDroneState: (event) => {
        applyState(event);
        // A plan may be waiting for this drone to land.
        useMissionsStore().checkWaiting(event.drone_id);
      },
      onCommandUpdated: (event) => {
        if (auth.can("command:send")) useCommandsStore().applyUpdate(event);
      },
      onMissionUpdated: (event) => useMissionsStore().applyEvent(event),
      onMissionRemoved: (event) => useMissionsStore().applyRemoved(event.id),
      onAlertRaised: (event) => useAlertsStore().applyUpdate(event),
      onAlertUpdated: (event) => useAlertsStore().applyUpdate(event),
      onAlertRemoved: (event) => useAlertsStore().applyRemoved(event.ids),
      onSandboxUpdated: (event) => sandbox.applyEvent(event),
      onSandboxRequired: () => {
        connection.set("offline");
        // Not a lost session. Ask what we have; if there is a live run after all, try again.
        void sandbox.refresh().then(() => {
          if (sandbox.joinable) rejoin();
        });
      },
      onAuthError: () => auth.logout("expired"),
    });
  }

  function stopRealtime(): void {
    clearTimeout(rejoinTimer);
    closeFleetSocket();
    useConnectionStore().set("offline");
  }

  /** A sandbox run is over or was replaced: forget its drones and their trails. */
  function purgeNamespace(namespace: string): void {
    retired.retire(namespace);
    const selection = useSelectionStore();
    // Silently: "drone was removed" is for a drone that disappears from a run that goes on.
    if (selection.selectedId && namespaceOf(selection.selectedId) === namespace) selection.reset();
    for (const id of [...drones.keys()]) if (namespaceOf(id) === namespace) drones.delete(id);
    for (const id of trails.keys()) if (namespaceOf(id) === namespace) trails.delete(id);
  }

  function clear(): void {
    clearTimeout(rejoinTimer);
    retired.clear();
    drones.clear();
    trails.clear();
    removing.clear();
    removeError.clear();
    tombstones.clear();
    loaded.done = false;
    loaded.failed = false;
    hasConnected = false;
  }

  return { drones, list, trails, loaded, removing, removeError, remove, applyState, loadAll, loadOne, startRealtime, stopRealtime, purgeNamespace, clear };
});
