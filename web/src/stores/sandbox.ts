// The caller's own simulation (ADR 0019): what it is, starting and stopping it, and following it
// through STARTING, RUNNING, STOPPING, STOPPED and FAILED. `sandbox.updated` pushes the changes;
// GET /sandbox is the source of truth, read after a (re)connect and polled while a change is due.
import { defineStore } from "pinia";
import { computed, ref, shallowReactive, watch } from "vue";
import { anonymousApi, api } from "../api/client";
import { serverNow } from "../api/serverClock";
import type { Sandbox, SandboxFaultAction, SandboxStart, SandboxState } from "../api/types";
import { humanToken } from "../auth/humanCheck";
import { reconnectFleetSocket } from "../realtime/socket";
import { useAlertsStore } from "./alerts";
import { useAuthStore } from "./auth";
import { useCommandsStore } from "./commands";
import { useConnectionStore } from "./connection";
import { useFleetStore } from "./fleet";
import { useMissionsStore } from "./missions";

/** What the demo starts by itself. Patrols are on so that a visitor sees the drones move. */
export const DEFAULT_START: Readonly<SandboxStart> = { drone_count: 5, patrols: true };

/** While STARTING or STOPPING: how often to ask, without and with a socket (a push can get lost). */
const POLL_OFFLINE_MS = 2000;

/**
 * Per user, in this tab (sessionStorage: it survives a reload; a new tab starts without it, as a new
 * visit): a simulation of theirs was seen starting or running here. A run
 * that ended after that shows "Simulation stopped"; one found already over shows the welcome card.
 */
const ranKey = (userId: string): string => `skyhaul.sandbox.ran.${userId}`;
function readRan(userId: string | undefined): boolean {
  if (!userId) return false;
  try {
    return sessionStorage.getItem(ranKey(userId)) === "1";
  } catch {
    return false; // Storage can be disabled by the browser.
  }
}
const POLL_LIVE_MS = 10_000;

/** A run only moves forward; a late or repeated answer cannot take it back. */
const RANK: Record<SandboxState, number> = { STARTING: 0, RUNNING: 1, STOPPING: 2, STOPPED: 3, FAILED: 3 };

const isJoinable = (state: SandboxState): boolean => state === "STARTING" || state === "RUNNING";
const isOver = (state: SandboxState): boolean => state === "STOPPED" || state === "FAILED";

export type ProblemKind = "busy" | "daily_limit" | "error";
export interface Problem {
  kind: ProblemKind;
  message: string;
  /** What failed, so "Try again" repeats the right thing. */
  during: "load" | "start";
}
/** What a visitor sees instead of the fleet. */
export type ScreenKind = "welcome" | "starting" | "stopping" | "stopped" | "failed" | ProblemKind;
export type ActionResult = { ok: true } | { ok: false; message: string };
export type FaultResult = { ok: true; message: string; receivedAt: string } | { ok: false; message: string };

const FAULT_DONE: Record<SandboxFaultAction, string> = {
  LINK_LOSS_30S: "Demo accepted a 30 s link drop. Check Alerts for link status.",
  NACK_NEXT: "Demo accepted a one-time command rejection. Check the command log for the result.",
  BATTERY_DRAIN: "Demo accepted 20× battery drain for 60 s. Only airborne drones lose charge.",
};

function faultFailure(status: number, retryAfterS: number): string {
  if (status === 429) {
    return `Too many faults. Try again ${retryAfterS > 0 ? `in ${Math.ceil(retryAfterS)} s` : "in a minute"}.`;
  }
  if (status === 404) return "This drone is not in a running simulation any more.";
  if (status === 503) return "The simulator did not take it. Try again.";
  if (status === 403) return "Not allowed";
  return "Could not break the drone";
}

/** An answer or a push from before the latest activity must not move the idle expiry back. */
function withLatestExpiry(known: Sandbox, next: Sandbox): Sandbox {
  const [before, after] = [known.idle_expires_at, next.idle_expires_at];
  return before && after && Date.parse(after) < Date.parse(before) ? { ...next, idle_expires_at: before } : next;
}

/**
 * Whether this server has sandboxes on, asked without a session and without creating anything:
 * every /sandbox route answers 404 to everyone while they are off, and 401 to a stranger when on.
 */
async function probeAvailability(): Promise<"enabled" | "disabled" | "error"> {
  try {
    const { response } = await anonymousApi.GET("/sandbox");
    if (response.status === 401) return "enabled";
    if (response.status === 404) return "disabled";
  } catch {
    return "error";
  }
  return "error";
}

export async function sandboxesEnabled(): Promise<boolean> {
  return (await probeAvailability()) === "enabled";
}

const HUMAN_CHECK_FAILED = "Could not confirm that you're a person. Try again.";

function startProblem(status: number, code: string | undefined, retryAfterS: number): Problem {
  const problem = (kind: ProblemKind, message: string): Problem => ({ kind, message, during: "start" });
  if (code === "sandbox_capacity") {
    return problem("busy", "All demo simulators are busy right now. Try again in a few minutes.");
  }
  if (code === "sandbox_daily_limit") {
    return problem("daily_limit", "Your network has used all of today's simulations. Come back tomorrow.");
  }
  if (status === 429) {
    const wait = retryAfterS > 0 ? ` in ${Math.ceil(retryAfterS / 60)} min` : " later";
    return problem("error", `Too many new simulations. Try again${wait}.`);
  }
  if (status === 409) return problem("error", "A simulation is already starting or stopping. Wait for it to finish.");
  if (code === "challenge_failed") return problem("error", HUMAN_CHECK_FAILED);
  if (code === "challenge_unavailable") {
    return problem("error", "The check that you're a person is unavailable. Try again in a minute.");
  }
  if (status === 403) return problem("error", "Not allowed");
  return problem("error", "Could not start the simulation");
}

export const useSandboxStore = defineStore("sandbox", () => {
  const sandbox = ref<Sandbox | null>(null);
  /** Sandboxes are on for this server (known after init). */
  const available = ref(false);
  /** The first answer about our sandbox has arrived. */
  const ready = ref(false);
  const starting = ref(false);
  const stopping = ref(false);
  const problem = ref<Problem | null>(null);
  /** A run of this user was seen live in this tab (see ranKey). */
  const ranHere = ref(false);
  /** The server wants a human check before a visitor's start: its public Turnstile site key (issue #314). */
  const challengeSiteKey = ref<string | null>(null);

  const live = computed(() => sandbox.value !== null && !isOver(sandbox.value.state));
  /** There is a run that a socket can join. */
  const joinable = computed(() => sandbox.value !== null && isJoinable(sandbox.value.state));

  /** A run is starting or stopping: the server refuses a new one meanwhile (409). */
  const changing = computed<"starting" | "stopping" | null>(() => {
    if (starting.value || sandbox.value?.state === "STARTING") return "starting";
    return sandbox.value?.state === "STOPPING" ? "stopping" : null;
  });

  const screen = computed<ScreenKind | null>(() => {
    if (starting.value) return "starting";
    if (problem.value && !live.value) return problem.value.kind;
    const current = sandbox.value;
    // A visitor's first run starts by itself (init); one found already over waits for a click.
    const visitor = useAuthStore().isVisitor;
    if (!current) return ready.value ? (visitor ? "welcome" : "stopped") : "starting";
    if (current.state === "RUNNING") return null;
    if (visitor && isOver(current.state) && !ranHere.value) return "welcome";
    return current.state.toLowerCase() as Lowercase<Exclude<SandboxState, "RUNNING">>;
  });

  /** Bumped by reset(): an answer that was in flight at sign-out is dropped. */
  let epoch = 0;
  /** Runs that a newer one replaced; their late events and answers are ignored. */
  const replaced = new Set<string>();
  let lastStart: SandboxStart | null = null;
  let initing: Promise<void> | null = null;
  /** The page that shows the sandbox is open; nothing is polled without it. */
  let watching = false;
  let pollTimer: ReturnType<typeof setTimeout> | undefined;

  function dropData(namespace: string): void {
    useFleetStore().purgeNamespace(namespace);
    useAlertsStore().purgeNamespace(namespace);
    useCommandsStore().purgeNamespace(namespace);
    useMissionsStore().purgeNamespace(namespace);
  }

  function markRan(): void {
    if (ranHere.value) return;
    ranHere.value = true;
    const id = useAuthStore().user?.id;
    try {
      if (id) sessionStorage.setItem(ranKey(id), "1");
    } catch {
      // The in-memory flag still covers this page.
    }
  }

  /** Take in a state of a run, from an answer of the API or from a push. */
  function adopt(next: Sandbox, source: "rest" | "push"): void {
    const current = sandbox.value;
    const sameRun = current?.namespace === next.namespace;
    if (current && sameRun) {
      if (RANK[next.state] < RANK[current.state]) return;
    } else {
      if (replaced.has(next.namespace)) return;
      if (current) {
        // A pushed end of a run we never saw says nothing about ours.
        if (source === "push" && !isJoinable(next.state)) return;
        replaced.add(current.namespace);
        dropData(current.namespace);
      }
    }
    const changed = !sameRun || current?.state !== next.state;
    sandbox.value = current && sameRun ? withLatestExpiry(current, next) : next;
    if (live.value) {
      problem.value = null;
      markRan();
    } else stopping.value = false;
    if (isOver(next.state)) dropData(next.namespace);

    // A visitor's socket sits in the room of one run (the server moves an admin's by itself).
    const offline = useConnectionStore().status !== "live";
    const needsRoom = (!sameRun && (current !== null || offline)) || (changed && next.state === "RUNNING" && offline);
    if (useAuthStore().isVisitor && isJoinable(next.state) && needsRoom) reconnectFleetSocket();
    if (changed && next.state === "RUNNING") {
      void useFleetStore().loadAll();
      void useAlertsStore().refetch();
      void useMissionsStore().refetch();
    }
    schedulePoll();
  }

  function applyEvent(event: Sandbox): void {
    if (!useAuthStore().can("sandbox:use")) return;
    available.value = true;
    adopt(event, "push");
  }

  /** Read GET /sandbox. "none": we never started one, or sandboxes are off (both 404). */
  async function refresh(): Promise<"ok" | "none" | "error"> {
    const started = epoch;
    try {
      const { data, response } = await api.GET("/sandbox");
      if (started !== epoch) return "error";
      if (data) {
        available.value = true;
        if (problem.value?.during === "load") problem.value = null;
        adopt(data, "rest");
        return "ok";
      }
      return response.status === 404 ? "none" : "error";
    } catch {
      return "error";
    }
  }

  function schedulePoll(): void {
    clearTimeout(pollTimer);
    const state = sandbox.value?.state;
    // Never while RUNNING: a request is activity, and a forgotten tab must be able to expire.
    if (!watching || (state !== "STARTING" && state !== "STOPPING")) return;
    const delay = useConnectionStore().status === "live" ? POLL_LIVE_MS : POLL_OFFLINE_MS;
    pollTimer = setTimeout(() => void refresh().then(schedulePoll), delay);
  }

  watch(() => useConnectionStore().status === "live", schedulePoll);

  /** Start a new simulation; the current one, if any, ends. Without options, the last ones asked for. */
  async function start(options: SandboxStart = lastStart ?? DEFAULT_START): Promise<ActionResult> {
    if (starting.value) return { ok: false, message: "A simulation is already starting" };
    const started = epoch;
    lastStart = options;
    problem.value = null;
    starting.value = true;
    // Started from this tab: if it ends, even before the POST answers, say how (not the welcome).
    markRan();
    let failure: Problem;
    let body: SandboxStart = options;
    if (useAuthStore().isVisitor && !challengeKnown) {
      await loadChallenge();
      if (started !== epoch) return { ok: true };
      if (!challengeKnown) {
        const message = "Could not reach the server";
        problem.value = { kind: "error", message, during: "start" };
        starting.value = false;
        return { ok: false, message };
      }
    }
    if (useAuthStore().isVisitor && challengeSiteKey.value) {
      // A fresh token for every start: Cloudflare accepts each one once.
      try {
        body = { ...options, challenge_token: await humanToken() };
      } catch {
        if (started !== epoch) return { ok: true };
        problem.value = { kind: "error", message: HUMAN_CHECK_FAILED, during: "start" };
        starting.value = false;
        return { ok: false, message: HUMAN_CHECK_FAILED };
      }
      if (started !== epoch) return { ok: true };
    }
    try {
      const { data, error, response } = await api.POST("/sandbox", { body });
      if (started !== epoch) return { ok: true };
      if (data) {
        available.value = true;
        adopt(data, "rest");
        starting.value = false;
        return { ok: true };
      }
      failure = startProblem(response.status, error?.error, Number(response.headers.get("Retry-After")));
    } catch {
      failure = { kind: "error", message: "Could not reach the server", during: "start" };
    }
    // The server may have ended the old run before refusing, or another tab holds one: read what is true.
    await refresh();
    if (started !== epoch) return { ok: true };
    if (!live.value) problem.value = failure;
    starting.value = false;
    return { ok: false, message: failure.message };
  }

  /** The row stays until the server says STOPPED (sandbox.updated or a poll). */
  async function stop(): Promise<ActionResult> {
    const started = epoch;
    stopping.value = true;
    let message = "Could not stop the simulation";
    try {
      const { data, response } = await api.DELETE("/sandbox");
      if (started !== epoch) return { ok: true };
      if (data) {
        adopt(data, "rest");
        stopping.value = false;
        return { ok: true };
      }
      if (response.status === 204) {
        await refresh();
        stopping.value = false;
        return { ok: true };
      }
      if (response.status === 403) message = "Not allowed";
    } catch {
      message = "Could not reach the server";
    }
    stopping.value = false;
    return { ok: false, message };
  }

  const pendingFaults = shallowReactive(new Map<string, SandboxFaultAction>());

  /** Break one of our drones on purpose; the effect arrives as telemetry, alerts and NACKs. */
  async function injectFault(droneId: string, action: SandboxFaultAction): Promise<FaultResult> {
    if (pendingFaults.has(droneId)) return { ok: false, message: "A demo fault is already pending." };
    const started = epoch;
    pendingFaults.set(droneId, action);
    try {
      const { response } = await api.POST("/sandbox/faults", {
        body: { drone_id: droneId, action },
        signal: AbortSignal.timeout(30_000),
      });
      if (response.ok) return { ok: true, message: FAULT_DONE[action], receivedAt: new Date(serverNow()).toISOString() };
      // 404: the run may be over and we missed the push.
      if (started === epoch && response.status === 404) void refresh();
      return { ok: false, message: faultFailure(response.status, Number(response.headers.get("Retry-After"))) };
    } catch {
      return { ok: false, message: "Could not reach the server" };
    } finally {
      if (started === epoch) pendingFaults.delete(droneId);
    }
  }

  /** A visitor asks whether the server wants a human check; staff are never checked. */
  /** Whether the server's answer about the check is known: 200 (a key) or 404 (no check). */
  let challengeKnown = false;

  async function loadChallenge(): Promise<void> {
    try {
      const { data, response } = await api.GET("/sandbox/challenge");
      if (data) challengeSiteKey.value = data.site_key;
      else if (response.status === 404) challengeSiteKey.value = null;
      challengeKnown = data !== undefined || response.status === 404;
    } catch {
      challengeKnown = false; // Asked again before the next start: never a start without a token by mistake.
    }
  }

  /**
   * Called when a page that shows the simulation opens. Always reads GET /sandbox first, so a reload
   * never starts a second run. Only a visitor who never had one gets one started for them, after the
   * human check when the server wants it (issue #314: bots don't pass it, so they hold no demo slots).
   */
  function init(): Promise<void> {
    watching = true;
    schedulePoll();
    initing ??= (async () => {
      const started = epoch;
      const auth = useAuthStore();
      ranHere.value = ranHere.value || readRan(auth.user?.id);
      if (problem.value?.during === "load") problem.value = null;
      const [found] = await Promise.all([refresh(), auth.isVisitor ? loadChallenge() : undefined]);
      if (started !== epoch) return;
      if (found === "none" && auth.isVisitor) {
        // A visitor's GET answers 404 only when they never had a run: sandboxes are on.
        available.value = true;
        ready.value = true;
        await start(DEFAULT_START);
      } else if (found === "none") {
        const availability = await probeAvailability();
        if (started !== epoch) return;
        available.value = availability === "enabled";
        if (availability === "error") {
          problem.value = { kind: "error", message: "Could not reach your simulation", during: "load" };
        }
      } else if (found === "error" && !sandbox.value) {
        problem.value = { kind: "error", message: "Could not reach your simulation", during: "load" };
      }
      if (started === epoch) ready.value = true;
    })().finally(() => {
      initing = null;
    });
    return initing;
  }

  /** "Start simulation", "Try again" and "Start again". */
  async function retry(): Promise<void> {
    if (screen.value === "welcome") {
      await start(DEFAULT_START);
    } else if (problem.value?.during === "load") {
      ready.value = false;
      await init();
    } else {
      await start();
    }
  }

  function leave(): void {
    watching = false;
    clearTimeout(pollTimer);
  }

  function reset(): void {
    challengeKnown = false;
    pendingFaults.clear();
    epoch += 1;
    leave();
    initing = null;
    lastStart = null;
    replaced.clear();
    sandbox.value = null;
    available.value = false;
    ready.value = false;
    starting.value = false;
    stopping.value = false;
    problem.value = null;
    ranHere.value = false;
  }

  const unavailableReason = computed(() => {
    if (available.value) return "";
    if (problem.value?.during === "load") return problem.value.message;
    return ready.value ? "Simulations are unavailable on this server" : "Checking simulation availability";
  });

  return {
    unavailableReason,
    sandbox,
    available,
    ready,
    starting,
    stopping,
    problem,
    challengeSiteKey,
    live,
    joinable,
    changing,
    screen,
    applyEvent,
    refresh,
    start,
    stop,
    pendingFaults,
    injectFault,
    init,
    retry,
    leave,
    reset,
  };
});
