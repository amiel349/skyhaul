// Missions (issue 41): the list, the open mission and its history. `mission.updated` and REST answers
// are merged by id in any order; REST is the source of truth after a reconnect or a refused action.
import { defineStore } from "pinia";
import { computed, reactive, ref, shallowReactive } from "vue";
import { api } from "../api/client";
import type { ApiError, Mission, MissionAbortAction, MissionEvent, MissionState, Waypoint } from "../api/types";
import { namespaceOf, retiredNamespaces } from "./namespace";

export type MissionAction = "start" | "cancel" | "abort";
export type MissionStateFilter = MissionState | "ALL";

export type CreateResult =
  | { ok: true; mission: Mission }
  | { ok: false; message: string; fields?: Record<string, string[]> };

const LINK_DOWN = "Could not reach the drone link, try again";
const UNREACHABLE = "Could not reach the server";

/**
 * How far a mission got. The API has no version field (design note Q2), so a state never goes back to a
 * lower rank, and the first final state stays.
 */
const RANK: Record<MissionState, number> = {
  PLANNED: 0,
  DISPATCHING: 1,
  ACTIVE: 2,
  COMPLETED: 3,
  ABORTED: 3,
  FAILED: 3,
  CANCELLED: 3,
};

export const isFinal = (state: MissionState): boolean => RANK[state] === 3;

/** Whether `incoming` is older than what we hold. */
function isStale(known: Mission, incoming: Mission): boolean {
  if (RANK[incoming.state] !== RANK[known.state]) return RANK[incoming.state] < RANK[known.state];
  if (isFinal(known.state)) return incoming.state !== known.state;
  // Progress never goes backwards (the server applies the same rule).
  return known.progress_pct !== null && (incoming.progress_pct === null || incoming.progress_pct < known.progress_pct);
}

const newestFirst = (a: Mission, b: Mission): number =>
  a.created_at !== b.created_at ? (a.created_at < b.created_at ? 1 : -1) : a.id < b.id ? 1 : -1;

/** Oldest first; entries of the same instant keep the order the server numbered them in. */
const inTimeOrder = (a: MissionEvent, b: MissionEvent): number => Date.parse(a.ts) - Date.parse(b.ts) || a.id - b.id;

function failureText(response: Response, body: ApiError | undefined, fallback: string): string {
  if (response.status === 403) return "Not allowed";
  if (body?.error === "command_not_sent") return LINK_DOWN;
  if (response.status === 429) {
    const wait = Number(response.headers.get("Retry-After"));
    return wait > 0 ? `Too many requests, wait ${wait} s` : "Too many requests, wait";
  }
  return body?.detail ?? fallback;
}

export const useMissionsStore = defineStore("missions", () => {
  const byId = shallowReactive(new Map<string, Mission>());
  const filter = reactive({ state: "ALL" as MissionStateFilter, droneId: "" });
  const status = reactive({ loaded: false, failed: false });
  /** The mission whose page is shown. */
  const openId = ref<string | null>(null);
  const openError = ref<string | null>(null);
  const events = shallowReactive(new Map<string, MissionEvent[]>());
  const eventsError = shallowReactive(new Set<string>());
  /** Lifecycle requests in flight and their last failure, per mission. */
  const pending = shallowReactive(new Map<string, MissionAction>());
  const actionError = shallowReactive(new Map<string, string>());
  /** Missions whose abort command the server took; the final state comes from the drone. */
  const abortSent = shallowReactive(new Set<string>());
  const saving = ref(false);
  const retired = retiredNamespaces();
  /** Bumped by reset(): an answer that was in flight at sign-out is dropped. */
  let epoch = 0;
  /** The create that has no definite answer yet; a retry of it reuses the key. */
  let attempt: { fingerprint: string; key: string } | null = null;
  /** History reads in flight; true when another one is wanted after it. */
  const reading = new Map<string, boolean>();

  const visible = computed(() =>
    [...byId.values()]
      .filter(
        (m) =>
          (filter.state === "ALL" || m.state === filter.state) &&
          (filter.droneId === "" || m.drone_id === filter.droneId),
      )
      .sort(newestFirst),
  );

  /** Insert or merge by id. An older state changes nothing. */
  function applyUpdate(incoming: Mission): void {
    if (retired.holds(incoming.drone_id)) return;
    const known = byId.get(incoming.id);
    if (!known || !isStale(known, incoming)) byId.set(incoming.id, incoming);
  }

  /** `mission.updated`: merge it, and read the history of the open mission again. */
  function applyEvent(incoming: Mission): void {
    applyUpdate(incoming);
    if (openId.value === incoming.id) void loadEvents(incoming.id);
  }

  async function load(): Promise<void> {
    const started = epoch;
    try {
      const { data } = await api.GET("/missions", {
        params: {
          query: {
            state: filter.state === "ALL" ? undefined : filter.state,
            drone_id: filter.droneId || undefined,
            limit: 200,
          },
        },
      });
      if (started !== epoch) return;
      status.failed = !data;
      if (!data) return;
      status.loaded = true;
      for (const item of data.items) applyUpdate(item);
    } catch {
      if (started === epoch) status.failed = true;
    }
  }

  function setFilter(patch: Partial<typeof filter>): void {
    Object.assign(filter, patch);
    void load();
  }

  /** The server's copy of one mission. */
  async function fetchOne(id: string): Promise<void> {
    const started = epoch;
    try {
      const { data } = await api.GET("/missions/{mission_id}", { params: { path: { mission_id: id } } });
      if (started !== epoch) return;
      if (data) applyUpdate(data);
      else if (!byId.has(id)) openError.value = "Could not load the mission";
    } catch {
      if (started === epoch && !byId.has(id)) openError.value = UNREACHABLE;
    }
  }

  /** One read at a time per mission: updates that arrive meanwhile ask for one more, not one each. */
  async function loadEvents(id: string): Promise<void> {
    if (reading.has(id)) {
      reading.set(id, true);
      return;
    }
    const started = epoch;
    reading.set(id, false);
    try {
      const { data } = await api.GET("/missions/{mission_id}/events", {
        params: { path: { mission_id: id }, query: { limit: 200 } },
      });
      if (started !== epoch) return;
      if (data) {
        eventsError.delete(id);
        // Entries are only ever added, so merging by id cannot take one away.
        const merged = new Map([...(events.get(id) ?? []), ...data.items].map((e) => [e.id, e]));
        events.set(id, [...merged.values()].sort(inTimeOrder));
      } else eventsError.add(id);
    } catch {
      if (started === epoch) eventsError.add(id);
    }
    if (started !== epoch) return;
    const again = reading.get(id);
    reading.delete(id);
    if (again) await loadEvents(id);
  }

  function open(id: string): void {
    openId.value = id;
    openError.value = null;
    void fetchOne(id);
    void loadEvents(id);
  }

  function close(): void {
    openId.value = null;
    openError.value = null;
  }

  /** After a reconnect: events sent while we were away are gone. Nothing to do before the first load. */
  async function refetch(): Promise<void> {
    if (!status.loaded) return;
    const id = openId.value;
    await Promise.all([load(), ...(id ? [fetchOne(id), loadEvents(id)] : [])]);
  }

  /** Plan a mission, with `start` also launch it. Null when a save is already running. */
  async function create(droneId: string, waypoints: Waypoint[], start: boolean): Promise<CreateResult | null> {
    if (saving.value) return null;
    const started = epoch;
    const fingerprint = JSON.stringify([droneId, waypoints, start]);
    if (attempt?.fingerprint !== fingerprint) attempt = { fingerprint, key: crypto.randomUUID() };
    saving.value = true;
    try {
      const { data, error, response } = await api.POST("/missions", {
        params: { header: { "Idempotency-Key": attempt.key } },
        body: { drone_id: droneId, waypoints, start },
      });
      if (data) {
        attempt = null;
        if (started === epoch) applyUpdate(data.mission);
        return { ok: true, mission: data.mission };
      }
      const body = error as ApiError | undefined;
      const notSent = body?.error === "command_not_sent";
      // A definite refusal ends the attempt. command_not_sent does too: that mission is stored as
      // FAILED, and the same key would only return it. After a 429 or another 5xx the key is kept.
      if (notSent || (response.status < 500 && response.status !== 429)) attempt = null;
      // Show what the server holds now: the live mission in the way, or the one that failed.
      if ((notSent || response.status === 409) && started === epoch) await load();
      return {
        ok: false,
        message: failureText(response, body, "Could not save the mission"),
        fields: response.status === 422 ? body?.fields : undefined,
      };
    } catch {
      return { ok: false, message: UNREACHABLE };
    } finally {
      if (started === epoch) saving.value = false;
    }
  }

  async function request(id: string, action: MissionAction, abortWith: MissionAbortAction) {
    const params = { path: { mission_id: id } };
    if (action === "cancel") {
      const { data, error, response } = await api.POST("/missions/{mission_id}/cancel", { params });
      return { mission: data, error, response };
    }
    const { data, error, response } =
      action === "start"
        ? await api.POST("/missions/{mission_id}/start", { params })
        : await api.POST("/missions/{mission_id}/abort", { params, body: { action: abortWith } });
    return { mission: data?.mission, error, response };
  }

  /** Launch, cancel or abort. Nothing is shown as done before the server says so. */
  async function act(id: string, action: MissionAction, abortWith: MissionAbortAction = "RETURN_HOME"): Promise<void> {
    if (pending.has(id)) return;
    const started = epoch;
    pending.set(id, action);
    actionError.delete(id);
    abortSent.delete(id);
    try {
      const { mission, error, response } = await request(id, action, abortWith);
      if (started !== epoch) return;
      if (mission) {
        applyUpdate(mission);
        if (action === "abort") abortSent.add(id);
      } else {
        actionError.set(id, failureText(response, error as ApiError | undefined, `Could not ${action} the mission`));
        if (response.status === 409 || response.status === 503) await fetchOne(id);
      }
      if (openId.value === id) void loadEvents(id);
    } catch {
      if (started === epoch) actionError.set(id, UNREACHABLE);
    } finally {
      if (started === epoch) pending.delete(id);
    }
  }

  /** A sandbox run is over or was replaced: its missions are gone. */
  function purgeNamespace(namespace: string): void {
    retired.retire(namespace);
    for (const mission of [...byId.values()]) {
      if (namespaceOf(mission.drone_id) !== namespace) continue;
      byId.delete(mission.id);
      events.delete(mission.id);
      if (openId.value === mission.id) close();
    }
    if (namespaceOf(filter.droneId) === namespace) filter.droneId = "";
  }

  function reset(): void {
    epoch += 1;
    attempt = null;
    retired.clear();
    for (const held of [byId, events, eventsError, pending, actionError, abortSent, reading]) held.clear();
    filter.state = "ALL";
    filter.droneId = "";
    status.loaded = false;
    status.failed = false;
    saving.value = false;
    close();
  }

  return {
    byId,
    filter,
    status,
    openId,
    openError,
    events,
    eventsError,
    pending,
    actionError,
    abortSent,
    saving,
    visible,
    applyUpdate,
    applyEvent,
    load,
    setFilter,
    loadEvents,
    open,
    close,
    refetch,
    create,
    act,
    purgeNamespace,
    reset,
  };
});
