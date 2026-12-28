// Missions (issue 41): the list, the open mission and its history. `mission.updated` and REST answers
// are merged by id in any order; REST is the source of truth after a reconnect or a refused action.
import { defineStore } from "pinia";
import { computed, reactive, ref, shallowReactive, watch } from "vue";
import { api } from "../api/client";
import type { ApiError, Command, Mission, MissionAbort, MissionEvent, MissionState, Waypoint } from "../api/types";
import { missionTitle } from "../missions/title";
import { useCommandsStore } from "./commands";
import { useSelectionStore } from "./selection";
import { useFleetStore } from "./fleet";
import { namespaceOf, retiredNamespaces } from "./namespace";

export type MissionAction = "start" | "cancel" | "abort";
export type MissionStateFilter = MissionState | "ALL";

export type CreateResult =
  | { ok: true; mission: Mission }
  | { ok: false; message: string; fields?: Record<string, string[]> };

export type RenameResult = { ok: true } | { ok: false; message: string; fields?: Record<string, string[]> };
/** What the Missions page narrows its listing by. */
export interface ListingQuery {
  state?: MissionState;
  droneId?: string;
}
/** `rateLimited` is the server's 429, `retryAfterS` its Retry-After: a bulk run stops there. */
export type RemoveResult =
  | { ok: true }
  | { ok: false; message: string; rateLimited?: boolean; retryAfterS?: number };

/** Said when a live mission is deleted: by the store before any request, or after the server's 409. */
export const LIVE_REMOVE_MESSAGE = "The mission is live. Abort it first";

/** How long a replacing plan waits for the old mission to end and the drone to land. */
export const REPLACE_WAIT_MS = 10 * 60 * 1000;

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
export const isLive = (state: MissionState): boolean => state === "DISPATCHING" || state === "ACTIVE";
/** A mission may be removed when it is not live (the server decides too: 409 mission_live). */
export const isRemovable = (state: MissionState): boolean => state === "PLANNED" || isFinal(state);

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
  const saveNotice = ref<{ droneId: string; text: string } | null>(null);
  const removing = shallowReactive(new Set<string>());
  const removeError = shallowReactive(new Map<string, string>());
  /** Said after someone else removed a mission whose delete dialog was open; cleared by the next open or delete. */
  const removedNotice = ref("");
  /**
   * Removed ids, kept for the session: a late mission.updated or an old answer must not bring one
   * back (ids are never reused, ADR 0023).
   */
  const tombstones = new Set<string>();
  /** Plans that start by themselves once the old mission of their drone has ended and the drone has landed. */
  const waiting = shallowReactive(new Map<string, { droneId: string; oldId: string }>());
  /**
   * A rename we made, until the server's echo comes back: a `mission.updated` built before it still
   * carries the old name and must not bring it back.
   */
  const renamed = new Map<string, { renamedTo: string | null; previous: string | null }>();
  const waitTimers = new Map<string, ReturnType<typeof setTimeout>>();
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
    if (tombstones.has(incoming.id) || retired.holds(incoming.drone_id)) return;
    const known = byId.get(incoming.id);
    let next = incoming;
    const rename = renamed.get(incoming.id);
    if (rename) {
      // The old name is ignored; our new one or anyone else's name ends the wait for the echo.
      if (incoming.name === rename.previous) next = { ...incoming, name: rename.renamedTo };
      else renamed.delete(incoming.id);
    }
    if (!known || !isStale(known, next)) byId.set(incoming.id, next);
  }

  /** `mission.updated`: merge it, and read the history of the open mission again. */
  function applyEvent(incoming: Mission): void {
    applyUpdate(incoming);
    if (openId.value === incoming.id) void loadEvents(incoming.id);
    checkWaiting(incoming.drone_id);
  }

  /** The server removed this mission for everyone (mission.removed, or the answer to our own DELETE). Safe to repeat. */
  function applyRemoved(id: string): void {
    const droneId = byId.get(id)?.drone_id;
    tombstones.add(id);
    renamed.delete(id);
    byId.delete(id);
    events.delete(id);
    for (const held of [eventsError, removing, pending, abortSent]) held.delete(id);
    for (const held of [actionError, removeError]) held.delete(id);
    endWait(id);
    if (openId.value === id) close();
    // A plan may have been waiting for this mission to end.
    if (droneId) checkWaiting(droneId);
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
      // A mission may have ended while we were away.
      for (const droneId of new Set(data.items.map((item) => item.drone_id))) checkWaiting(droneId);
    } catch {
      if (started === epoch) status.failed = true;
    }
  }

  /**
   * The live missions (DISPATCHING and ACTIVE) of every drone, whatever the panel's filter says, for a page
   * that shows them next to the drones. It only merges by id: the panel's list and filter are untouched, and
   * the panel's own loads never drop what this brought. `status` is the panel's, so it is not changed here.
   */
  async function loadLive(droneId?: string): Promise<void> {
    const started = epoch;
    for (const state of ["DISPATCHING", "ACTIVE"] as const) {
      try {
        const { data } = await api.GET("/missions", { params: { query: { state, drone_id: droneId, limit: 200 } } });
        if (started !== epoch) return;
        for (const item of data?.items ?? []) applyUpdate(item);
      } catch {
        // The column then shows what the store holds; a failed read is not worth an error here.
      }
    }
  }

  /**
   * The Missions page's own listing: every state, narrowed by the page's filters, newest first. Like loadLive it
   * only merges by id (the panel's list, filter and `status` are untouched). The cursor of the next page is kept
   * here with the filter it belongs to, so a cursor of an older filter is never used.
   */
  const listing = reactive({
    cursor: null as string | null,
    forKey: "",
    loading: false,
    /** The first page of the current filter could not be read. */
    failed: false,
    /** Load more failed. */
    moreFailed: false,
    loaded: false,
    /** What the page last asked for: a reconnect reads it again. */
    query: {} as ListingQuery,
  });
  const listingKey = (query: ListingQuery): string => JSON.stringify([query.state, query.droneId]);

  async function readListing(query: ListingQuery, cursor?: string) {
    const { data } = await api.GET("/missions", {
      params: { query: { state: query.state, drone_id: query.droneId || undefined, limit: 200, cursor } },
    });
    return data;
  }

  /**
   * The first page for these filters. With `reconcile` (after a reconnect) a row we held that matches the
   * filter and that the answer no longer contains is dropped: it was removed while we were away. With more
   * pages to come the answer says nothing about rows at or below its last one (it is newest first).
   */
  async function loadAll(query: ListingQuery = {}, reconcile = false): Promise<void> {
    const started = epoch;
    const key = listingKey(query);
    const heldBefore = [...byId.values()];
    listing.forKey = key;
    listing.query = query;
    listing.cursor = null;
    listing.failed = false;
    listing.moreFailed = false;
    // A load more of another filter may still be on its way: it must not block this one's.
    listing.loading = false;
    let data: Awaited<ReturnType<typeof readListing>>;
    try {
      data = await readListing(query);
    } catch {
      data = undefined;
    }
    if (started !== epoch || listing.forKey !== key) return;
    listing.failed = !data;
    if (!data) return;
    listing.loaded = true;
    if (reconcile) {
      const listed = new Set(data.items.map((item) => item.id));
      const floor = data.next_cursor ? data.items.at(-1)?.created_at : undefined;
      for (const held of heldBefore) {
        const matches =
          (!query.state || held.state === query.state) && (!query.droneId || held.drone_id === query.droneId);
        if (!matches || listed.has(held.id) || !byId.has(held.id)) continue;
        if (floor === undefined || held.created_at > floor) byId.delete(held.id);
      }
    }
    for (const item of data.items) applyUpdate(item);
    listing.cursor = data.next_cursor ?? null;
    for (const droneId of new Set(data.items.map((item) => item.drone_id))) checkWaiting(droneId);
  }

  /** The next page of the filters of the last loadAll. */
  async function loadMore(query: ListingQuery = {}): Promise<void> {
    const started = epoch;
    const key = listingKey(query);
    const cursor = listing.cursor;
    if (!cursor || listing.forKey !== key || listing.loading) return;
    listing.loading = true;
    listing.moreFailed = false;
    let data: Awaited<ReturnType<typeof readListing>>;
    try {
      data = await readListing(query, cursor);
    } catch {
      data = undefined;
    }
    if (started !== epoch) return;
    // The filter changed meanwhile: the new filter's state is not ours to touch.
    const current = listing.forKey === key;
    if (current) listing.loading = false;
    if (!data) {
      if (current) listing.moreFailed = true;
      return;
    }
    for (const item of data.items) applyUpdate(item);
    if (current) listing.cursor = data.next_cursor ?? null;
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
      if (data) {
        applyUpdate(data);
        checkWaiting(data.drone_id);
      } else if (openId.value === id && !byId.has(id)) openError.value = "Could not load the mission";
    } catch {
      if (started === epoch && openId.value === id && !byId.has(id)) openError.value = UNREACHABLE;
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

  // Keep this active even when the Drone tab has unmounted the mission inspector.
  const selection = useSelectionStore();
  watch(
    () => selection.selectedId,
    (owner) => {
      const id = openId.value;
      if (id && (!owner || byId.get(id)?.drone_id !== owner)) close();
    },
    { flush: "sync" },
  );

  async function open(id: string): Promise<void> {
    // Both the list and planner have the mission already. History can outlive its aircraft.
    const owner = byId.get(id)?.drone_id;
    selection.select(owner && useFleetStore().drones.has(owner) ? owner : null);
    removedNotice.value = "";
    openId.value = id;
    openError.value = null;
    await Promise.all([fetchOne(id), loadEvents(id)]);
  }

  function close(): void {
    openId.value = null;
    openError.value = null;
  }

  /** After a reconnect: events sent while we were away are gone. Nothing to do before the first load. */
  async function refetch(): Promise<void> {
    if (!status.loaded && !listing.loaded) return;
    const id = openId.value;
    await Promise.all([
      ...(status.loaded ? [load()] : []),
      // The Missions page's own listing, if it was opened.
      ...(listing.loaded ? [loadAll(listing.query, true)] : []),
      ...(id ? [fetchOne(id), loadEvents(id)] : []),
    ]);
  }

  /** Plan a mission, with `start` also launch it. Null when a save is already running. */
  async function create(
    droneId: string,
    waypoints: Waypoint[],
    start: boolean,
    name: string | null = null,
  ): Promise<CreateResult | null> {
    if (saving.value) return null;
    const started = epoch;
    const fingerprint = JSON.stringify([droneId, waypoints, start, name]);
    if (attempt?.fingerprint !== fingerprint) attempt = { fingerprint, key: crypto.randomUUID() };
    saving.value = true;
    try {
      const { data, error, response } = await api.POST("/missions", {
        params: { header: { "Idempotency-Key": attempt.key } },
        body: { drone_id: droneId, waypoints, start, ...(name ? { name } : {}) },
      });
      if (started !== epoch || retired.holds(droneId)) return null;
      if (data) {
        attempt = null;
        applyUpdate(data.mission);
        return { ok: true, mission: data.mission };
      }
      const body = error as ApiError | undefined;
      const notSent = body?.error === "command_not_sent";
      // A definite refusal ends the attempt. command_not_sent does too: that mission is stored as
      // FAILED, and the same key would only return it. After a 429 or another 5xx the key is kept.
      if (notSent || (response.status < 500 && response.status !== 429)) attempt = null;
      // Show what the server holds now: the live mission in the way, or the one that failed.
      if (notSent || response.status === 409) await load();
      if (started !== epoch || retired.holds(droneId)) return null;
      return {
        ok: false,
        message: failureText(response, body, "Could not save the mission"),
        fields: response.status === 422 ? body?.fields : undefined,
      };
    } catch {
      if (started !== epoch || retired.holds(droneId)) return null;
      return { ok: false, message: UNREACHABLE };
    } finally {
      if (started === epoch) saving.value = false;
    }
  }

  async function request(id: string, action: MissionAction, abortWith: MissionAbort) {
    const params = { path: { mission_id: id } };
    if (action === "cancel") {
      const { data, error, response } = await api.POST("/missions/{mission_id}/cancel", { params });
      return { mission: data, commands: [], error, response };
    }
    const { data, error, response } =
      action === "start"
        ? await api.POST("/missions/{mission_id}/start", { params })
        : await api.POST("/missions/{mission_id}/abort", { params, body: abortWith });
    return { mission: data?.mission, commands: data?.commands ?? [], error, response };
  }

  /** Launch, cancel or abort. Nothing is shown as done before the server says so. */
  async function act(
    id: string,
    action: MissionAction,
    abortWith: MissionAbort = { action: "RETURN_HOME" },
  ): Promise<Command[] | null> {
    if (pending.has(id)) return null;
    const started = epoch;
    pending.set(id, action);
    actionError.delete(id);
    abortSent.delete(id);
    try {
      const { mission, commands, error, response } = await request(id, action, abortWith);
      if (started !== epoch) return null;
      if (mission) {
        applyUpdate(mission);
        if (action === "abort") {
          if (abortWith.action !== "GOTO") abortSent.add(id);
          const commandStore = useCommandsStore();
          for (const command of commands) commandStore.applyUpdate(command);
        }
        checkWaiting(mission.drone_id);
      } else {
        actionError.set(id, failureText(response, error as ApiError | undefined, `Could not ${action} the mission`));
        if (response.status === 409 || response.status === 503) await fetchOne(id);
      }
      if (openId.value === id) void loadEvents(id);
      return mission ? commands : null;
    } catch {
      if (started === epoch) actionError.set(id, UNREACHABLE);
      return null;
    } finally {
      if (started === epoch) pending.delete(id);
    }
  }

  /** Rename a mission; `null` clears the name. */
  async function rename(id: string, name: string | null): Promise<RenameResult> {
    const started = epoch;
    try {
      const { data, error, response } = await api.PATCH("/missions/{mission_id}", {
        params: { path: { mission_id: id } },
        body: { name },
      });
      if (started !== epoch) return { ok: true };
      if (data) {
        const known = byId.get(id);
        // The name is the answer's whatever its progress: an older state must not drop it.
        if (known) {
          if (known.name !== data.name) renamed.set(id, { renamedTo: data.name, previous: known.name });
          byId.set(id, { ...known, name: data.name });
        }
        else applyUpdate(data);
        if (openId.value === id) void loadEvents(id);
        return { ok: true };
      }
      if (response.status === 404) {
        applyRemoved(id);
        return { ok: false, message: "This mission was removed" };
      }
      return {
        ok: false,
        message: failureText(response, error as ApiError | undefined, "Could not rename the mission"),
        fields: response.status === 422 ? (error as ApiError | undefined)?.fields : undefined,
      };
    } catch {
      return { ok: false, message: UNREACHABLE };
    }
  }

  /** Remove a mission for everyone. The row leaves only once the server agreed (404: it was already gone). */
  async function remove(id: string): Promise<RemoveResult> {
    const started = epoch;
    removeError.delete(id);
    removedNotice.value = "";
    // It went live after the dialog was opened: do not even ask the server.
    const known = byId.get(id);
    if (known && isLive(known.state)) {
      removeError.set(id, LIVE_REMOVE_MESSAGE);
      return { ok: false, message: LIVE_REMOVE_MESSAGE };
    }
    removing.add(id);
    // The delete has started: the plan must not launch by itself any more. If the delete fails the
    // wait is not resumed; the plan stays PLANNED and the dispatcher can launch it by hand.
    endWait(id);
    let message: string;
    let limit: { rateLimited: true; retryAfterS?: number } | undefined;
    try {
      const { error, response } = await api.DELETE("/missions/{mission_id}", { params: { path: { mission_id: id } } });
      if (started !== epoch) return { ok: true };
      if (response.ok || response.status === 404) {
        applyRemoved(id);
        return { ok: true };
      }
      if (response.status === 409) {
        message = LIVE_REMOVE_MESSAGE;
        await fetchOne(id);
      } else {
        message = failureText(response, error as ApiError | undefined, "Could not remove the mission");
        if (response.status === 429) {
          const wait = Number(response.headers.get("Retry-After"));
          limit = { rateLimited: true, ...(wait > 0 ? { retryAfterS: wait } : {}) };
        }
      }
    } catch {
      message = UNREACHABLE;
    } finally {
      if (started === epoch) removing.delete(id);
    }
    if (started === epoch && byId.has(id)) removeError.set(id, message);
    return { ok: false, message, ...limit };
  }

  /** The mission's title with its drone's name ("Sandbox drone 5 · 12 stops" when it has no name). */
  function titleOf(mission: Mission): string {
    return missionTitle(mission, useFleetStore().drones.get(mission.drone_id)?.name);
  }

  /** The live mission of a drone, if we hold one. */
  function liveOf(droneId: string): Mission | undefined {
    return [...byId.values()].find((m) => m.drone_id === droneId && isLive(m.state));
  }

  function endWait(planId: string): void {
    clearTimeout(waitTimers.get(planId));
    waitTimers.delete(planId);
    waiting.delete(planId);
  }

  /**
   * Replace the live mission of a drone. In this order, so that closing the page at any step loses
   * nothing: save the plan as PLANNED, abort the live mission with RETURN_HOME, then wait (here, while
   * the page is open) for it to end and the drone to land. A failure names its step and leaves the plan PLANNED.
   */
  /**
   * "Save and launch" over the live mission `oldId` that the person confirmed replacing. The plan is always
   * meant to run: it is saved, `oldId` is aborted if it is still live, and the plan launches once that mission
   * has ended and the drone has landed (at once if both are true already). `oldId` is the confirmed one, never
   * looked up again: a different mission that went live meanwhile is not aborted, and the plan says why it
   * did not launch.
   */
  async function replaceLive(
    droneId: string,
    oldId: string,
    waypoints: Waypoint[],
    name: string | null,
  ): Promise<CreateResult | null> {
    const saved = await create(droneId, waypoints, false, name);
    if (!saved?.ok) return saved;
    const plan = saved.mission;
    const old = byId.get(oldId);
    const other = liveOf(droneId);
    if (other && other.id !== oldId) {
      actionError.set(
        plan.id,
        `"${titleOf(other)}" went live on this drone meanwhile, so nothing was aborted and the new plan was not launched. It is saved as PLANNED; launch it when that mission has ended.`,
      );
      return saved;
    }
    // Ended by itself while the question was open: nothing to abort, the waiting flow launches the plan.
    if (old && !isFinal(old.state) && !(await abortForReplace(old, plan.id))) return saved;
    waiting.set(plan.id, { droneId, oldId });
    waitTimers.set(
      plan.id,
      setTimeout(() => {
        endWait(plan.id);
        if (byId.get(plan.id)?.state !== "PLANNED") return;
        actionError.set(plan.id, "Stopped waiting after 10 minutes. The plan is saved as PLANNED; launch it when the drone has landed.");
      }, REPLACE_WAIT_MS),
    );
    checkWaiting(droneId);
    return saved;
  }

  /** Abort the replaced mission. False when it is still live and could not be aborted: the plan says why. */
  async function abortForReplace(old: Mission, planId: string): Promise<boolean> {
    await act(old.id, "abort");
    if (abortSent.has(old.id)) return true;
    // The old mission may have ended by itself meanwhile (409): read it again before calling this a failure.
    await fetchOne(old.id);
    const now = byId.get(old.id);
    if (now && !isFinal(now.state)) {
      const why = actionError.get(old.id) ?? "the abort was not sent";
      actionError.set(planId, `Step 2 failed: could not abort "${titleOf(old)}" (${why}). The new plan is saved as PLANNED.`);
      return false;
    }
    return true;
  }

  /** Start the plans waiting for this drone whose old mission has ended and that has landed. */
  function checkWaiting(droneId: string): void {
    for (const [planId, wait] of [...waiting]) {
      if (wait.droneId !== droneId) continue;
      const plan = byId.get(planId);
      // Launched by hand, cancelled or removed meanwhile: nothing to wait for.
      if (!plan || plan.state !== "PLANNED") {
        endWait(planId);
        continue;
      }
      if (removing.has(planId)) continue;
      const old = byId.get(wait.oldId);
      const landed = useFleetStore().drones.get(droneId)?.state?.flight_state === "LANDED";
      // Ended in any way, or removed by someone else: the drone is free once it has landed.
      const ended = !old || isFinal(old.state);
      if (!landed || !ended) continue;
      endWait(planId);
      void launchWaiting(planId);
    }
  }

  async function launchWaiting(planId: string): Promise<void> {
    if (removing.has(planId)) return;
    await act(planId, "start");
    const plan = byId.get(planId);
    if (plan?.state === "PLANNED" && actionError.has(planId)) {
      actionError.set(planId, `Step 4 failed: could not launch the new plan (${actionError.get(planId)}). It is saved as PLANNED.`);
    }
  }

  /** A sandbox run is over or was replaced: its missions are gone. */
  function purgeNamespace(namespace: string): void {
    retired.retire(namespace);
    if (saveNotice.value && namespaceOf(saveNotice.value.droneId) === namespace) saveNotice.value = null;
    for (const mission of [...byId.values()]) {
      if (namespaceOf(mission.drone_id) !== namespace) continue;
      byId.delete(mission.id);
      events.delete(mission.id);
      endWait(mission.id);
      if (openId.value === mission.id) close();
    }
    if (namespaceOf(filter.droneId) === namespace) filter.droneId = "";
  }

  function reset(): void {
    epoch += 1;
    attempt = null;
    retired.clear();
    for (const planId of [...waiting.keys()]) endWait(planId);
    tombstones.clear();
    renamed.clear();
    for (const held of [byId, events, eventsError, pending, actionError, abortSent, reading, removing, removeError]) {
      held.clear();
    }
    filter.state = "ALL";
    filter.droneId = "";
    status.loaded = false;
    status.failed = false;
    Object.assign(listing, { cursor: null, forKey: "", loading: false, failed: false, moreFailed: false, loaded: false, query: {} });
    removedNotice.value = "";
    saving.value = false;
    saveNotice.value = null;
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
    saveNotice,
    removing,
    removeError,
    removedNotice,
    waiting,
    visible,
    applyUpdate,
    applyEvent,
    applyRemoved,
    checkWaiting,
    liveOf,
    titleOf,
    replaceLive,
    /** Stop waiting for the drone to land: the plan stays PLANNED and is launched by hand. */
    stopWaiting: endWait,
    rename,
    remove,
    load,
    loadLive,
    listing,
    loadAll,
    loadMore,
    setFilter,
    loadEvents,
    fetchOne,
    open,
    close,
    refetch,
    create,
    act,
    purgeNamespace,
    reset,
  };
});
