import { defineStore } from "pinia";
import { computed, reactive, ref, shallowReactive } from "vue";
import { serverNow } from "../api/serverClock";
import { api } from "../api/client";
import type {
  Alert,
  AlertFilter,
  AlertRemovePreview,
  AlertRemoveRequest,
  AlertSeverity,
  components,
} from "../api/types";

import { useCommandsStore } from "./commands";
import { namespaceOf, retiredNamespaces } from "./namespace";

interface HomeAttempt {
  droneId: string;
  receivedAt: number;
  commandId: string | null;
}

interface HomeError {
  expiresAt: number;
  error: string;
  droneId: string;
}

export type SeverityFilter = AlertSeverity | "ALL";

/** `rateLimited`: the server said 429. `retryAfterS` is its Retry-After, when it sent one. */
export type RateLimit = { rateLimited?: boolean; retryAfterS?: number };

export type AckResult =
  | { ok: true; already: boolean }
  | ({ ok: false; kind: "forbidden" | "not_found" | "failed"; message: string } & RateLimit);

export type RemoveFailure = { ok: false; message: string } & RateLimit;
export type RemoveResult = { ok: true } | RemoveFailure;
export type DryRunResult = ({ ok: true } & AlertRemovePreview) | RemoveFailure;
/** `changed`: the server no longer matches the confirmed count (409 alerts_changed); nothing was removed. */
export type BulkRemoveResult =
  | { ok: true; removed: number; capped: boolean }
  | (RemoveFailure & { changed: boolean });

type AlertPage = components["schemas"]["AlertPage"];

/** The same meaning as the server's filter (GET /alerts and POST /alerts/remove): every given field must match. */
export function matchesFilter(alert: Alert, filter: AlertFilter): boolean {
  return (
    (filter.severity === undefined || alert.severity === filter.severity) &&
    (filter.drone_id === undefined || alert.drone_id === filter.drone_id) &&
    (filter.open === undefined || filter.open === !alert.cleared_at)
  );
}

function removeRequest(filter: AlertFilter, rest: { dry_run: boolean; expected?: number }): AlertRemoveRequest {
  // The server refuses an empty filter unless the caller says it means every alert.
  return Object.keys(filter).length === 0 ? { filter, all: true, ...rest } : { filter, ...rest };
}

/** The wait a 429 asks for, in seconds (undefined when the server named none). */
function retryAfter(response: Response): number | undefined {
  const wait = Number(response.headers.get("Retry-After"));
  return Number.isFinite(wait) && wait > 0 ? wait : undefined;
}

const tooMany = (wait: number | undefined): string =>
  wait ? `Too many requests, wait ${wait} s` : "Too many requests, try again shortly";

const failureMessage = (status: number, general: string, wait?: number): string =>
  status === 403 ? "Not allowed" : status === 429 ? tooMany(wait) : general;
const UNREACHABLE = "Could not reach the server";

const SEVERITY_RANK: Record<AlertSeverity, number> = { CRITICAL: 0, WARNING: 1, INFO: 2 };

/** Unread = open (not cleared) and not yet acknowledged by anyone. */
const isUnread = (alert: Alert): boolean => !alert.cleared_at && !alert.acknowledged_at;

/** The group an alert sits in: needs attention (open, nobody has it), acknowledged, then cleared. */
function group(alert: Alert): number {
  if (alert.cleared_at) return 2;
  return alert.acknowledged_at ? 1 : 0;
}

/** Within a group CRITICAL comes first, then the newest. */
function order(a: Alert, b: Alert): number {
  if (group(a) !== group(b)) return group(a) - group(b);
  if (a.severity !== b.severity) return SEVERITY_RANK[a.severity] - SEVERITY_RANK[b.severity];
  if (a.raised_at !== b.raised_at) return a.raised_at < b.raised_at ? 1 : -1;
  return a.id < b.id ? 1 : a.id > b.id ? -1 : 0;
}

/**
 * Merge two states of one alert. The API has no version field (design note Q2), so a state only
 * moves forward: once acknowledged or cleared, a late older event cannot undo it.
 */
function merge(known: Alert, incoming: Alert): Alert {
  return {
    ...incoming,
    acknowledged_by: known.acknowledged_by ?? incoming.acknowledged_by,
    acknowledged_at: known.acknowledged_at ?? incoming.acknowledged_at,
    cleared_at: known.cleared_at ?? incoming.cleared_at,
  };
}

const same = (a: Alert, b: Alert): boolean => JSON.stringify(a) === JSON.stringify(b);

export const useAlertsStore = defineStore("alerts", () => {
  const byId = shallowReactive(new Map<string, Alert>());
  /** The dispatcher's view. The API filters the same way; rows we already hold are filtered here too. */
  const filter = reactive({ severity: "ALL" as SeverityFilter, droneId: "", openOnly: true });
  const loadError = reactive({ failed: false });
  /** The open alerts were read at least once (REST), so a count of them means something. */
  const openLoaded = ref(false);
  /** The last read of the open alerts failed. With `openLoaded` it means what we hold may be out of date. */
  const openFailed = ref(false);
  /** The server has more open alerts than the ones we hold (the first page of the open alerts had a next page). */
  const openMore = ref(false);
  // The Map tray and Alerts page share a send guard per aircraft and a receipt per event.
  const homeRequests = shallowReactive(new Map<string, HomeAttempt>());
  const homeReceipts = shallowReactive(new Map<string, HomeAttempt | HomeError>());
  const ackError = shallowReactive(new Map<string, string>());
  const acking = shallowReactive(new Set<string>());
  const removeError = shallowReactive(new Map<string, string>());
  const removing = shallowReactive(new Set<string>());
  /**
   * Removed ids, kept for the session: a late alert.raised, alert.updated or old answer must not
   * bring one back (ids are never reused, ADR 0020).
   */
  const tombstones = new Set<string>();
  const retired = retiredNamespaces();
  /** Bumped by reset(): an answer that was in flight at sign-out is dropped. */
  let epoch = 0;
  /**
   * Where the next page of the current filter starts. Only the page that answered the filter we show
   * counts: `forKey` names that filter, so a cursor of an older filter is never used.
   */
  const paging = reactive({
    cursor: null as string | null,
    forKey: "",
    loading: false,
    /** Loading more failed. Separate from `loadError`, which is the first page's. */
    failed: false,
    /** Load more ran for this filter: a refetch must not move the cursor back to the first page's. */
    deep: false,
  });

  const sorted = computed(() => [...byId.values()].sort(order));
  /** What the table's filters ask the server for. */
  const activeFilter = computed<AlertFilter>(() => ({
    ...(filter.severity === "ALL" ? {} : { severity: filter.severity }),
    ...(filter.droneId === "" ? {} : { drone_id: filter.droneId }),
    ...(filter.openOnly ? { open: true } : {}),
  }));
  const filterKey = (query: AlertFilter): string => JSON.stringify([query.severity, query.drone_id, query.open]);
  /** The server has more alerts for the current filters than the ones we hold. */
  const hasMore = computed(() => paging.cursor !== null && paging.forKey === filterKey(activeFilter.value));
  const visible = computed(() => sorted.value.filter((alert) => matchesFilter(alert, activeFilter.value)));
  /**
   * Every open alert we hold, whatever the Alerts page filters say: the tray on the map reads this one.
   * Unacknowledged first, CRITICAL first, newest first (the order of `sorted`).
   */
  const open = computed(() => sorted.value.filter((alert) => !alert.cleared_at));
  const openCritical = computed(() => open.value.filter((alert) => alert.severity === "CRITICAL").length);
  /** The open alerts were read and the last read failed: what shows may be out of date. */
  const stale = computed(() => openLoaded.value && openFailed.value);
  /** Unread = open (not cleared) and not yet acknowledged by anyone. */
  const unread = computed(() => sorted.value.filter(isUnread).length);
  /** Unread among the rows the table shows, so the count beside the title never contradicts the table. */
  const visibleUnread = computed(() => visible.value.filter(isUnread).length);

  async function sendHome({ id, drone_id: droneId }: Alert): Promise<void> {
    if (retired.holds(droneId) || tombstones.has(id)) return;
    const started = epoch;
    const attempt = { droneId, receivedAt: serverNow(), commandId: null };
    homeRequests.set(droneId, attempt);
    homeReceipts.set(id, attempt);
    const result = await useCommandsStore().send(droneId, "RETURN_HOME", {});
    // A delayed POST must not replace the result of a newer retry.
    if (started !== epoch || retired.holds(droneId) || homeRequests.get(droneId) !== attempt) return;
    if (result.ok) {
      const receipt = { droneId, commandId: result.command.id, receivedAt: serverNow() };
      homeRequests.set(droneId, receipt);
      if (!tombstones.has(id)) homeReceipts.set(id, receipt);
    } else {
      homeRequests.delete(droneId);
      const wait = result.retryAfterS ? ` ${result.retryAfterS} s` : "";
      const expiresAt = serverNow() + (result.retryAfterS ?? 30) * 1000;
      if (!tombstones.has(id)) homeReceipts.set(id, { droneId, expiresAt, error: `Return home failed: ${result.message}${wait}` });
    }
  }

  /** Insert or merge by id. An older state, or a duplicate, changes nothing. */
  function applyUpdate(incoming: Alert): void {
    if (tombstones.has(incoming.id) || retired.holds(incoming.drone_id)) return;
    const known = byId.get(incoming.id);
    if (!known) {
      byId.set(incoming.id, incoming);
      return;
    }
    const next = merge(known, incoming);
    if (!same(known, next)) byId.set(incoming.id, next);
  }

  /** The server removed these for everyone (alert.removed, or the answer to our own DELETE). Safe to repeat. */
  function applyRemoved(ids: readonly string[]): void {
    for (const id of ids) {
      tombstones.add(id);
      byId.delete(id);
      homeReceipts.delete(id);
      ackError.delete(id);
      removeError.delete(id);
    }
  }

  /** A sandbox run is over or was replaced: its alerts are gone. */
  function purgeNamespace(namespace: string): void {
    retired.retire(namespace);
    for (const id of homeRequests.keys()) if (namespaceOf(id) === namespace) homeRequests.delete(id);
    for (const [id, receipt] of homeReceipts) if (namespaceOf(receipt.droneId) === namespace) homeReceipts.delete(id);
    applyRemoved([...byId.values()].filter((a) => namespaceOf(a.drone_id) === namespace).map((a) => a.id));
    if (namespaceOf(filter.droneId) === namespace) filter.droneId = "";
  }

  /** `quiet`: a failure is the caller's to report, and the table's own error (`loadError`) is left alone. */
  async function fetchPage(query: AlertFilter, cursor?: string, quiet = false): Promise<AlertPage | null> {
    try {
      const { data } = await api.GET("/alerts", { params: { query: { ...query, limit: 200, cursor } } });
      if (!data) {
        if (!quiet) loadError.failed = true;
        return null;
      }
      if (!quiet) loadError.failed = false;
      return data;
    } catch {
      if (!quiet) loadError.failed = true;
      return null;
    }
  }

  /**
   * Fetch the alerts matching `query` and make what we hold agree: merge the page, and drop a matching
   * row the answer no longer contains (cleared or removed while we were not listening).
   */
  async function sync(query: AlertFilter): Promise<void> {
    const started = epoch;
    // Only an alert we already held when the request left can be judged gone: the answer is a
    // snapshot, so one raised over the socket while it was in flight is newer and must stay.
    const heldBefore = [...byId.keys()];
    const page = await fetchPage(query);
    // The open alerts with no other filter are what the tray and the navigation count.
    const isOpenRead = query.open === true && query.severity === undefined && query.drone_id === undefined;
    if (started !== epoch) return;
    if (isOpenRead) openFailed.value = !page;
    if (!page) return;
    if (isOpenRead) openMore.value = page.next_cursor != null;
    const listed = new Set(page.items.map((a) => a.id));
    // The list is newest first. With more pages to come, it says nothing about rows at or below its last one.
    const floor = page.next_cursor ? page.items.at(-1)?.raised_at : undefined;
    for (const id of heldBefore) {
      const alert = byId.get(id);
      if (!alert || listed.has(id) || !matchesFilter(alert, query)) continue;
      if (floor === undefined || alert.raised_at > floor) byId.delete(id);
    }
    for (const item of page.items) applyUpdate(item);
    if (query.open === true) openLoaded.value = true;
    // The first page of the filter on screen says whether there is more.
    if (filterKey(query) === filterKey(activeFilter.value)) {
      const key = filterKey(query);
      // More pages were loaded for this filter: their cursor is deeper than this first page's.
      if (!(paging.deep && paging.forKey === key)) {
        paging.cursor = page.next_cursor ?? null;
        paging.deep = false;
      }
      paging.forKey = key;
    }
  }

  /** Fetch the next page of the current filters and add it. Nothing is dropped: the page says nothing about other rows. */
  async function loadMore(): Promise<void> {
    const started = epoch;
    const query = { ...activeFilter.value };
    const key = filterKey(query);
    const cursor = paging.cursor;
    if (!cursor || paging.forKey !== key || paging.loading) return;
    paging.loading = true;
    paging.failed = false;
    const page = await fetchPage(query, cursor, true);
    if (started !== epoch) return;
    paging.loading = false;
    if (!page) {
      paging.failed = true;
      return;
    }
    for (const item of page.items) applyUpdate(item);
    // The filter may have changed while this was on its way: then its cursor is no longer ours to move.
    if (paging.forKey === key) {
      paging.cursor = page.next_cursor ?? null;
      paging.deep = true;
    }
  }

  /** Fetch what the current filters ask for (`?open=`, `?drone_id=`, `?severity=`). */
  async function load(): Promise<void> {
    await sync({ ...activeFilter.value });
  }

  /**
   * Refresh after opening the page or a socket reconnect. REST is the source of truth: first the open
   * alerts (the unread count needs all of them), then the current filters if they ask for something else.
   */
  async function refetch(): Promise<void> {
    const started = epoch;
    await sync({ open: true });
    if (started !== epoch) return;
    if (!filter.openOnly || filter.droneId !== "" || filter.severity !== "ALL") await load();
  }

  function setFilter(patch: Partial<typeof filter>): void {
    Object.assign(filter, patch);
    void load();
  }

  async function ack(id: string): Promise<AckResult> {
    const started = epoch;
    ackError.delete(id);
    acking.add(id);
    try {
      const { data, response } = await api.POST("/alerts/{alert_id}/ack", { params: { path: { alert_id: id } } });
      if (started !== epoch) return { ok: true, already: false };
      if (data) {
        applyUpdate(data);
        return { ok: true, already: false };
      }
      if (response.status === 409) {
        // Someone else got there first: quietly show who, no error.
        await refetch();
        return { ok: true, already: true };
      }
      const wait = retryAfter(response);
      const result: AckResult =
        response.status === 403
          ? { ok: false, kind: "forbidden", message: "Not allowed" }
          : response.status === 404
            ? { ok: false, kind: "not_found", message: "Alert not found" }
            : response.status === 429
              ? { ok: false, kind: "failed", message: tooMany(wait), rateLimited: true, retryAfterS: wait }
              : { ok: false, kind: "failed", message: "Could not acknowledge the alert" };
      ackError.set(id, result.message);
      return result;
    } catch {
      const result: AckResult = { ok: false, kind: "failed", message: "Could not reach the server" };
      if (started === epoch) ackError.set(id, result.message);
      return result;
    } finally {
      if (started === epoch) acking.delete(id);
    }
  }

  /** Remove one alert for everyone. The row leaves only once the server agreed. */
  async function remove(id: string): Promise<RemoveResult> {
    const started = epoch;
    removeError.delete(id);
    removing.add(id);
    let message: string;
    let limit: RateLimit = {};
    try {
      const { response } = await api.DELETE("/alerts/{alert_id}", { params: { path: { alert_id: id } } });
      if (started !== epoch) return { ok: true };
      if (response.ok) {
        applyRemoved([id]);
        return { ok: true };
      }
      const wait = retryAfter(response);
      message = failureMessage(response.status, "Could not remove the alert", wait);
      if (response.status === 429) limit = { rateLimited: true, retryAfterS: wait };
    } catch {
      message = UNREACHABLE;
    } finally {
      if (started === epoch) removing.delete(id);
    }
    // Someone else may have removed it while our call failed: then there is no row to explain.
    if (started === epoch && byId.has(id)) removeError.set(id, message);
    return { ok: false, message, ...limit };
  }

  /** How many alerts a bulk removal with this filter would remove now. Changes nothing. */
  async function dryRun(target: AlertFilter): Promise<DryRunResult> {
    try {
      const { data, response } = await api.POST("/alerts/remove", { body: removeRequest(target, { dry_run: true }) });
      if (data && "matched" in data) return { ok: true, matched: data.matched, capped: data.capped };
      return { ok: false, message: failureMessage(response.status, "Could not remove the alerts") };
    } catch {
      return { ok: false, message: UNREACHABLE };
    }
  }

  /**
   * Remove every alert matching `target`, only if there are still `expected` of them. The answer has
   * counts and no ids, so the rows are reconciled by filter (alert.removed brings the ids if we are connected).
   */
  async function removeMatching(target: AlertFilter, expected: number): Promise<BulkRemoveResult> {
    const started = epoch;
    // A row that arrives while the call is in flight was not part of what the user confirmed.
    const heldBefore = [...byId.keys()];
    try {
      const { data, error, response } = await api.POST("/alerts/remove", {
        body: removeRequest(target, { dry_run: false, expected }),
      });
      if (data && "removed" in data) {
        const done = { ok: true, removed: data.removed, capped: data.capped } as const;
        if (started !== epoch) return done;
        if (!data.capped) {
          // Every match is gone. Not tombstoned: a held row may be stale, and the reload then brings it back.
          for (const id of heldBefore) {
            const alert = byId.get(id);
            if (alert && matchesFilter(alert, target)) byId.delete(id);
          }
        }
        // When capped, only the server knows which rows went. Either way the next matches move into the table.
        await sync(target);
        return done;
      }
      const changed = response.status === 409 && error?.error === "alerts_changed";
      // Show what the server holds now before the user is asked again.
      if (changed && started === epoch) await sync(target);
      return { ok: false, changed, message: failureMessage(response.status, "Could not remove the alerts") };
    } catch {
      return { ok: false, changed: false, message: UNREACHABLE };
    }
  }

  function reset(): void {
    epoch += 1;
    tombstones.clear();
    retired.clear();
    homeRequests.clear();
    homeReceipts.clear();
    removeError.clear();
    removing.clear();
    byId.clear();
    ackError.clear();
    acking.clear();
    loadError.failed = false;
    openLoaded.value = false;
    openFailed.value = false;
    openMore.value = false;
    filter.severity = "ALL";
    filter.droneId = "";
    filter.openOnly = true;
    paging.cursor = null;
    paging.forKey = "";
    paging.loading = false;
    paging.failed = false;
    paging.deep = false;
  }

  return {
    byId,
    filter,
    activeFilter,
    loadError,
    openLoaded,
    openFailed,
    openMore,
    open,
    openCritical,
    stale,
    homeRequests,
    homeReceipts,
    sendHome,
    ackError,
    acking,
    removeError,
    removing,
    visible,
    hasMore,
    paging,
    loadMore,
    unread,
    visibleUnread,
    applyUpdate,
    applyRemoved,
    purgeNamespace,
    load,
    refetch,
    setFilter,
    ack,
    remove,
    dryRun,
    removeMatching,
    reset,
  };
});
