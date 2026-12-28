// The first-action sequence (issue 431): a new visitor's first order, its result, then "Or just ask".
// The cards (FirstActionCard.vue) only show what this store decides. The rules, in one place:
// - visitors only, on the Map page, with their simulation RUNNING;
// - once per browser: the mark is set as soon as the first card shows, so a reload or a new simulation
//   never shows it again;
// - never over a drone the visitor selected, and never while the chat is open (the card waits for it to close);
// - closing any card ends the sequence; Try this stays as the lasting guide.
// What the visitor did is read from the stores (their own commands), never from a click here, so a command
// sent from the drone panel or the chat counts the same as one sent from the card.
import { defineStore } from "pinia";
import { computed, ref, watch } from "vue";
import type { Command } from "../api/types";
import { useAuthStore } from "./auth";
import { useChatStore } from "./chat";
import { useCommandsStore } from "./commands";
import { useFleetStore } from "./fleet";
import { namespaceOf } from "./namespace";
import { useSandboxStore } from "./sandbox";
import { useSelectionStore } from "./selection";

export const SEEN_KEY = "skyhaul.first-action.v1";

export type FirstActionStage = "order" | "result" | "chat";

function wasSeen(): boolean {
  try {
    return localStorage.getItem(SEEN_KEY) === "seen";
  } catch {
    return true; // no storage: never risk showing it on every visit
  }
}

function markSeen(): void {
  try {
    localStorage.setItem(SEEN_KEY, "seen");
  } catch {
    // Not kept: this visit still shows it only once (the store remembers).
  }
}

export const useFirstActionStore = defineStore("firstAction", () => {
  const auth = useAuthStore();
  const chat = useChatStore();
  const commands = useCommandsStore();
  const fleet = useFleetStore();
  const sandbox = useSandboxStore();
  const selection = useSelectionStore();

  /** The namespace whose sequence is under way, from the moment the first card showed. */
  const namespace = ref<string | null>(null);
  /** The commands that were there when the first card showed: only what the visitor sends after it counts. */
  let before = new Set<string>();
  const ended = ref(false);
  /** A send from the card that never became a command (not sent, rate limited, unreachable). */
  const sendError = ref<string | null>(null);
  /** The page that may show a card is open (FleetView sets it). */
  const onMap = ref(false);

  const running = computed(() =>
    sandbox.sandbox?.state === "RUNNING" ? sandbox.sandbox : null,
  );
  /** The visitor's own direct commands of this run, oldest first: a patrol's launch has a mission. */
  const own = computed<Command[]>(() => {
    const ns = namespace.value;
    const me = auth.user?.id;
    if (!ns || !me) return [];
    const rows: Command[] = [];
    for (const [droneId, list] of commands.byDrone) {
      if (namespaceOf(droneId) !== ns) continue;
      for (const row of list) {
        if (row.requested_by !== me || row.mission_id !== null) continue;
        if (before.has(row.id)) continue;
        rows.push(row);
      }
    }
    return rows.sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
  });
  const latest = computed(() => own.value.at(-1) ?? null);
  const accepted = computed(() => own.value.filter((row) => row.status === "ACKED").length);

  const stage = computed<FirstActionStage | null>(() => {
    if (!namespace.value || ended.value) return null;
    if (accepted.value >= 2) return "chat";
    return latest.value ? "result" : "order";
  });
  /** What the page shows: nothing while the chat is open or off the Map page. */
  const visible = computed(() => (onMap.value && !chat.drawerOpen ? stage.value : null));

  // The sequence may begin: the visitor's first run is up, its drones are listed, nothing is selected.
  const mayBegin = computed(
    () =>
      auth.isVisitor &&
      onMap.value &&
      running.value !== null &&
      namespace.value === null &&
      !ended.value &&
      !chat.drawerOpen &&
      selection.selectedId === null &&
      firstDrone(running.value.drone_ids) !== null,
  );
  watch(mayBegin, (may) => {
    const run = running.value;
    if (!may || !run || wasSeen()) return;
    const drone = firstDrone(run.drone_ids);
    if (!drone) return;
    markSeen();
    namespace.value = run.namespace;
    before = new Set([...commands.byDrone.values()].flat().map((row) => row.id));
    selection.select(drone); // no centring, no Follow: the map stays where the visitor left it
  }, { immediate: true });

  function firstDrone(ids: readonly string[]): string | null {
    return [...ids].sort().find((id) => fleet.drones.has(id)) ?? null;
  }

  // The chat card is only for someone who has not found the chat: skip it if they have used it (at any time,
  // even after New chat cleared the thread), or if the chat is open when it is due.
  const chatUsed = ref(false);
  watch(() => chat.turns.length > 0, (used) => {
    if (used) chatUsed.value = true;
  }, { immediate: true });
  watch([stage, chatUsed], ([next]) => {
    if (next === "chat" && (chatUsed.value || chat.drawerOpen)) ended.value = true;
  });
  // A new simulation (or none) ends the sequence of the old one.
  watch(
    () => running.value?.namespace ?? null,
    (ns) => {
      if (namespace.value !== null && ns !== namespace.value) end();
    },
  );

  function end(): void {
    ended.value = true;
    sendError.value = null;
    selection.goToRequest = null; // a Go to the panel never took must not start by itself later
  }

  /** Send the selected drone home: the card's first order. */
  async function sendHome(droneId: string): Promise<void> {
    sendError.value = null;
    const result = await commands.send(droneId, "RETURN_HOME", {});
    if (!result.ok) sendError.value = result.message;
  }

  /** Ask SkyhaulAI, from the result card or an example of the chat card: the chat opens and the sequence ends. */
  function askSkyhaulAI(text?: string): void {
    end();
    chat.openDrawer(text);
  }

  return { stage, visible, latest, accepted, sendError, onMap, sendHome, askSkyhaulAI, end };
});
