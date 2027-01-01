import { defineStore } from "pinia";
import { computed, onScopeDispose, shallowRef, watch } from "vue";
import type { Command, DroneLiveState, Mission } from "../api/types";
import { activeGoto, latestAcceptedMovement, reportedGotoCandidate } from "../commands/activeGoto";
import type { Tone } from "../components/status";
import { useAuthStore } from "./auth";
import { namespaceOf } from "./namespace";
import { useSandboxStore } from "./sandbox";

export const OUTCOMES = {
  ARRIVED: { text: "Arrived", tone: "ok" },
  COMPLETED: { text: "Mission completed", tone: "ok" },
  ABORTED: { text: "Mission aborted", tone: "warn" },
  FAILED: { text: "Mission failed", tone: "crit" },
  REFUSED: { text: "Refused", tone: "crit" },
  NO_ANSWER: { text: "No answer", tone: "crit" },
  CHAT: { text: "Chat request", tone: "crit" },
} satisfies Record<string, { text: string; tone: Tone }>;

type Kind = keyof typeof OUTCOMES;
/** A command that failed where the dispatcher may not see it. Kept off the fleet row. */
export type NoticeKind = Extract<Kind, "REFUSED" | "NO_ANSWER" | "CHAT">;
interface FlightOutcome {
  id: string;
  kind: Kind;
  droneId: string;
  at: string;
  /** A notice's sentence, with the drone names as they were when it happened. */
  text?: string;
  /** A chat summary's failed drones, one line each. */
  details?: string[];
}
export type CommandNotice = FlightOutcome & { kind: NoticeKind; text: string };

interface History {
  recent: (FlightOutcome & { unread: boolean })[];
  rows: Record<string, FlightOutcome>;
  seen: Record<string, string>;
}

const RECENT_LIMIT = 30;
const TOAST_MS = 6000;
const emptyHistory = (): History => ({ recent: [], rows: {}, seen: {} });
const storageKey = (id: string) => `skyhaul.flight-outcomes.${id}`;
const time = (value: string) => Date.parse(value);
const dispatchedAt = (command: Command): number =>
  command.status === "PENDING" || command.status === "FAILED" ? -Infinity : time(command.sent_at ?? command.created_at);

function restore(id: string): History {
  try {
    const stored = sessionStorage.getItem(storageKey(id));
    const parsed: Partial<History> | null = stored ? JSON.parse(stored) : null;
    return parsed && Array.isArray(parsed.recent) && parsed.rows && parsed.seen
      ? { recent: parsed.recent, rows: parsed.rows, seen: parsed.seen }
      : emptyHistory();
  } catch {
    return emptyHistory();
  }
}

export function arrivalCandidate(before: DroneLiveState | null, after: DroneLiveState): after is DroneLiveState & { ts: string } {
  return Boolean(
    before?.ts && after.ts && time(before.ts) < time(after.ts) && reportedGotoCandidate(before)
    && after.flight_state === "HOVERING" && after.link === "UP" && !after.target && !after.mission_id,
  );
}

export const useFlightOutcomesStore = defineStore("flightOutcomes", () => {
  const auth = useAuthStore();
  const sandbox = useSandboxStore();
  const history = shallowRef(emptyHistory());
  const pendingToasts = shallowRef<FlightOutcome[]>([]);
  let timer: ReturnType<typeof setTimeout> | undefined;
  onScopeDispose(() => clearTimeout(timer));
  const scope = computed(() => sandbox.joinable ? sandbox.sandbox?.namespace : undefined);

  function includes(droneId: string): boolean {
    const namespace = namespaceOf(droneId);
    return Boolean(auth.user && (scope.value === namespace || (!auth.isVisitor && !namespace.startsWith("sb"))));
  }

  const recent = computed(() => history.value.recent.filter((event) => includes(event.droneId)));
  const rowDroneIds = computed(() => Object.keys(history.value.rows).filter(includes));
  const unread = computed(() => recent.value.filter((event) => event.unread).length);
  const toast = computed(() => pendingToasts.value.find((event) => includes(event.droneId)));
  const forDrone = (id: string) => includes(id) ? history.value.rows[id] : undefined;

  watch(() => auth.user?.id, (id, previous) => {
    try {
      if (previous) sessionStorage.removeItem(storageKey(previous));
    } catch {
      // Storage can be disabled by the browser.
    }
    history.value = id ? restore(id) : emptyHistory();
    pendingToasts.value = [];
    clearTimeout(timer);
    timer = undefined;
  }, { immediate: true, flush: "sync" });

  function save(next: History): void {
    history.value = next;
    if (!auth.user) return;
    try {
      sessionStorage.setItem(storageKey(auth.user.id), JSON.stringify(next));
    } catch {
      // The in-memory history still works when storage is unavailable.
    }
  }

  /** A command failure goes ahead of the routine news that waits, and after the toast on screen. */
  function queueToast(event: FlightOutcome): void {
    const queue = pendingToasts.value;
    const isNotice = ({ text }: FlightOutcome): boolean => text !== undefined;
    const showing = queue.findIndex(({ id }) => id === toast.value?.id);
    const routine = queue.findIndex((waiting, index) => index > showing && !isNotice(waiting));
    const at = isNotice(event) && routine !== -1 ? routine : queue.length;
    pendingToasts.value = [...queue.slice(0, at), event, ...queue.slice(at)];
    startToast();
  }

  function startToast(): void {
    if (timer !== undefined || !pendingToasts.value.length) return;
    timer = setTimeout(() => {
      timer = undefined;
      dismissToast();
    }, TOAST_MS);
  }

  function dismissToast(): void {
    clearTimeout(timer);
    timer = undefined;
    const id = toast.value?.id ?? pendingToasts.value[0]?.id;
    pendingToasts.value = pendingToasts.value.filter((event) => event.id !== id);
    startToast();
  }

  function add(event: FlightOutcome, commands: readonly Command[] | null): void {
    if (!includes(event.droneId) || !Number.isFinite(time(event.at))) return;
    const { seen, rows, recent } = history.value;
    if (seen[event.id]) return;
    const current = rows[event.droneId];
    const newerCommand = commands?.some((command) => dispatchedAt(command) > time(event.at));
    save({
      seen: { ...seen, [event.id]: event.droneId },
      rows: commands && !newerCommand && (!current || time(event.at) >= time(current.at))
        ? { ...rows, [event.droneId]: event }
        : rows,
      recent: [{ ...event, unread: true }, ...recent]
        .sort((a, b) => time(b.at) - time(a.at)).slice(0, RECENT_LIMIT),
    });
    queueToast(event);
  }

  function arrived(droneId: string, before: DroneLiveState | null, after: DroneLiveState, commands: readonly Command[]): void {
    if (!arrivalCandidate(before, after) || !activeGoto(before, commands)) return;
    const command = latestAcceptedMovement(commands);
    if (!command || !before?.ts || time(command.created_at) > time(before.ts)) return;
    add({ id: `goto:${command.id}`, droneId, kind: "ARRIVED", at: after.ts }, commands);
  }

  function missionEnded(mission: Mission, commands: readonly Command[]): void {
    const { id, drone_id, state, ended_at } = mission;
    if (!ended_at || (state !== "COMPLETED" && state !== "ABORTED" && state !== "FAILED")) return;
    add({ id: `mission:${id}`, droneId: drone_id, kind: state, at: ended_at }, commands);
  }

  /** Bell and toast only: a failed command does not change the row's flight outcome. */
  function notice(event: CommandNotice): void {
    add(event, null);
  }

  function commandSent(command: Command): void {
    const row = forDrone(command.drone_id);
    if (!row || dispatchedAt(command) <= time(row.at)) return;
    const rows = { ...history.value.rows };
    delete rows[command.drone_id];
    save({ ...history.value, rows });
  }

  function markRead(): void {
    if (!unread.value) return;
    save({
      ...history.value,
      recent: history.value.recent.map((event) => includes(event.droneId) ? { ...event, unread: false } : event),
    });
  }

  /**
   * Clear all: this browser's history in the user's scope, and any toast still waiting. The fleet
   * rows keep their outcome, and `seen` stays so a cleared event never comes back.
   */
  function clear(): void {
    save({ ...history.value, recent: history.value.recent.filter((event) => !includes(event.droneId)) });
    const showing = toast.value;
    pendingToasts.value = pendingToasts.value.filter((event) => !includes(event.droneId));
    if (showing) {
      clearTimeout(timer);
      timer = undefined;
    }
  }

  function purgeNamespace(namespace: string): void {
    const keep = (id: string) => namespaceOf(id) !== namespace;
    const { recent, rows, seen } = history.value;
    save({
      recent: recent.filter((event) => keep(event.droneId)),
      rows: Object.fromEntries(Object.entries(rows).filter(([id]) => keep(id))),
      seen: Object.fromEntries(Object.entries(seen).filter(([, id]) => keep(id))),
    });
    const showing = pendingToasts.value[0];
    pendingToasts.value = pendingToasts.value.filter((event) => keep(event.droneId));
    if (showing && !keep(showing.droneId)) {
      clearTimeout(timer);
      timer = undefined;
      startToast();
    }
  }

  return { recent, unread, toast, rowDroneIds, forDrone, arrived, missionEnded, notice, commandSent, markRead, clear, dismissToast, purgeNamespace };
});
