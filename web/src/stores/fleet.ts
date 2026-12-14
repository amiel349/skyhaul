import { defineStore } from "pinia";
import { computed, markRaw, shallowReactive } from "vue";
import { api, automatically } from "../api/client";
import type { Drone, DroneLiveState, DroneStateEvent } from "../api/types";
import { activeGoto, reportedGotoCandidate } from "../commands/activeGoto";
import { closeFleetSocket, openFleetSocket, reconnectFleetSocket } from "../realtime/socket";
import { useAlertsStore } from "./alerts";
import { useAuthStore } from "./auth";
import { useChatStore } from "./chat";
import { useCommandsStore } from "./commands";
import { useConnectionStore } from "./connection";
import { arrivalCandidate, useFlightOutcomesStore } from "./flightOutcomes";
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
  // POSITION and HEARTBEAT update the live state independently. Keep the last in-flight
  // destination until both the target has cleared and the flight state is HOVERING.
  const flightEvidence = new Map<string, DroneLiveState>();
  let hasConnected = false;
  const retired = retiredNamespaces();
  let rejoinTimer: ReturnType<typeof setTimeout> | undefined;

  function recordTrail({ drone_id, state }: DroneStateEvent): void {
    if (state.position) recordPoint(trails, drone_id, state.position);
  }

  /** Keep a state only if it is not older than the stored one (events may arrive out of order). */
  function applyState(event: DroneStateEvent): void {
    if (retired.holds(event.drone_id)) return;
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
      if (retired.holds(id)) return "not_found";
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
      if (retired.holds(item.id)) continue;
      const kept = previous.get(item.id)?.state ?? null;
      // An event that already arrived may be newer than the page.
      const state = stamp(kept) > stamp(item.state) ? kept : item.state;
      drones.set(item.id, { id: item.id, name: item.name, home: item.home, state });
    }
    for (const id of trails.keys()) if (!drones.has(id)) trails.delete(id); // removed drones
    for (const id of flightEvidence.keys()) if (!drones.has(id)) flightEvidence.delete(id);
    loaded.done = true;
    loaded.failed = false;
  }

  /** socket.io gave up (the server closed the socket or refused it): connect again shortly. */
  function rejoin(): void {
    clearTimeout(rejoinTimer);
    rejoinTimer = setTimeout(reconnectFleetSocket, REJOIN_MS);
  }

  function observeArrival(
    { drone_id, state }: DroneStateEvent,
    before: DroneLiveState | null,
    auth: ReturnType<typeof useAuthStore>,
  ): void {
    if (before && reportedGotoCandidate(before)) flightEvidence.set(drone_id, before);
    const evidence = flightEvidence.get(drone_id);
    if (!evidence) return;

    if (state.link !== "UP" || state.mission_id || (state.flight_state !== "FLYING" && state.flight_state !== "HOVERING")) {
      flightEvidence.delete(drone_id);
      return;
    }
    if (!arrivalCandidate(evidence, state)) return;
    flightEvidence.delete(drone_id);

    const commands = useCommandsStore();
    const outcomes = useFlightOutcomesStore();
    const account = auth.user?.id;
    const consider = () => outcomes.arrived(drone_id, evidence, state, commands.forDrone(drone_id));
    if (activeGoto(evidence, commands.forDrone(drone_id))) {
      consider();
    } else {
      // A tab can open mid-flight, with no live command event in its cache.
      const current = () => account === auth.user?.id && !retired.holds(drone_id);
      void automatically(() => commands.loadMovement(drone_id, current)).then(() => {
        if (current()) consider();
      });
    }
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
        connection.touch();
        const reconnected = hasConnected;
        hasConnected = true;
        // The resync is the app's own work, not the visitor's: it must not keep a forgotten
        // sandbox alive (issue 123). A token refresh reconnects the socket every 15 minutes.
        void automatically(() => {
          const reads: Promise<unknown>[] = [];
          // A visitor's socket may connect only after the page loaded (the sandbox came later).
          if (reconnected || auth.isVisitor) {
            // Events sent while we were away are gone: REST is the source of truth.
            reads.push(loadAll(), useAlertsStore().refetch(), useMissionsStore().refetch());
          }
          if (auth.can("command:send")) {
            const commands = useCommandsStore();
            for (const id of useFlightOutcomesStore().rowDroneIds) reads.push(commands.load(id));
          }
          if (auth.can("sandbox:use") && sandbox.sandbox?.state === "RUNNING") {
            reads.push(useChatStore().reloadPendingCommands());
          }
          // The role may have changed while we were away (issue 44).
          if (reconnected) reads.push(auth.refreshUser());
          if (auth.can("sandbox:use") && sandbox.available) reads.push(sandbox.refresh());
          return Promise.allSettled(reads);
        });
      },
      onDisconnect: (reason) => {
        connection.set("reconnecting");
        // The server closes a visitor's socket when their sandbox changes namespace.
        if (reason === "io server disconnect" && auth.isVisitor) rejoin();
      },
      onDroneState: (event) => {
        connection.touch();
        const before = drones.get(event.drone_id)?.state ?? null;
        applyState(event);
        if (!retired.holds(event.drone_id) && auth.can("command:send") && stamp(event.state) >= stamp(before)) {
          observeArrival(event, before, auth);
        }
        // A plan may be waiting for this drone to land.
        useMissionsStore().checkWaiting(event.drone_id);
      },
      onCommandUpdated: (event) => {
        connection.touch();
        if (auth.can("command:send")) useCommandsStore().applyUpdate(event, true);
      },
      onMissionUpdated: (event) => {
        connection.touch();
        const missions = useMissionsStore();
        missions.applyEvent(event);
        if (missions.byId.get(event.id)?.state === event.state && !retired.holds(event.drone_id)) {
          useFlightOutcomesStore().missionEnded(event, useCommandsStore().forDrone(event.drone_id));
        }
      },
      onMissionRemoved: (event) => {
        connection.touch();
        useMissionsStore().applyRemoved(event.id);
      },
      onAlertRaised: (event) => {
        connection.touch();
        useAlertsStore().applyUpdate(event);
      },
      onAlertUpdated: (event) => {
        connection.touch();
        useAlertsStore().applyUpdate(event);
      },
      onAlertRemoved: (event) => {
        connection.touch();
        useAlertsStore().applyRemoved(event.ids);
      },
      onSandboxUpdated: (event) => {
        connection.touch();
        sandbox.applyEvent(event);
      },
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
    useFlightOutcomesStore().purgeNamespace(namespace);
    const selection = useSelectionStore();
    // Silently: "drone was removed" is for a drone that disappears from a run that goes on.
    if (selection.selectedId && namespaceOf(selection.selectedId) === namespace) selection.reset();
    for (const id of [...drones.keys()]) if (namespaceOf(id) === namespace) drones.delete(id);
    for (const id of trails.keys()) if (namespaceOf(id) === namespace) trails.delete(id);
    for (const id of flightEvidence.keys()) if (namespaceOf(id) === namespace) flightEvidence.delete(id);
  }

  function clear(): void {
    clearTimeout(rejoinTimer);
    retired.clear();
    drones.clear();
    trails.clear();
    flightEvidence.clear();
    loaded.done = false;
    loaded.failed = false;
    hasConnected = false;
  }

  return { drones, list, trails, loaded, applyState, loadAll, loadOne, startRealtime, stopRealtime, purgeNamespace, clear };
});
