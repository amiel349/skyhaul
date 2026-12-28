import type { components } from "@contracts/api/copilot-api.v1";
import { defineStore } from "pinia";
import { computed, getCurrentScope, onScopeDispose, reactive, ref, watch } from "vue";
import { api, copilotApi } from "../api/client";
import { serverNow } from "../api/serverClock";
import { useAuthStore } from "./auth";
import { useCommandNoticesStore } from "./commandNotices";
import { useCommandsStore } from "./commands";
import { useMapPickStore, type Point } from "./mapPick";

type Schemas = components["schemas"];
export interface ChatTurn {
  id: number;
  text: string;
  /** The point picked with Pick on map that this message carried. */
  mapPoint?: Point;
  reply?: Schemas["MessageReply"];
  result?: Schemas["ConfirmReply"];
  error?: string;
  /** Set when the server refused with 429: `until` is when to try again (server clock, ms), or null when it did not say. */
  limit?: { until: number | null };
  consumed: boolean;
  cancelled?: boolean;
}

const CHANGED = "Things changed. Please ask again.";
const UNKNOWN = "The launch or command may have been sent. Check the fleet before asking again.";
const NEW_CHAT_FAILED = "Could not start a new chat. Please try again.";

function limitOf(response: Response): ChatTurn["limit"] {
  if (response.status !== 429) return undefined;
  const retry = Number(response.headers.get("Retry-After"));
  // The server clock, as the status line compares it with: a browser clock that is off would hide or keep the line.
  return { until: Number.isFinite(retry) && retry > 0 ? serverNow() + retry * 1000 : null };
}

function messageError(response: Response, error?: Schemas["Error"]): string {
  if (response.status === 429) {
    const retry = Number(response.headers.get("Retry-After"));
    if (Number.isFinite(retry) && retry > 0) {
      const reset = new Date(serverNow() + retry * 1000);
      return `Chat limit reached. Try again at ${reset.toLocaleString()}.`;
    }
    return "Chat limit reached. Please try again later.";
  }
  return error?.message || "Chat is unavailable.";
}

/**
 * The acknowledgement of the Google data and age notice, kept in this browser per role until it is
 * unticked: a new simulation or chat does not ask again, and a visitor and an admin on one browser
 * never inherit each other's. Only the flag is saved; the server never reads it (each message
 * carries it). Change the version when the notice's terms change, so that everyone is asked again.
 */
const NOTICE_KEY = "skyhaul.chat.googleNotice.v1";
const noticeKey = (role: string): string => `${NOTICE_KEY}.${role}`;

function savedNotice(role: string | undefined): boolean {
  if (!role) return false; // signed out: nobody has agreed
  try {
    return localStorage.getItem(noticeKey(role)) === "accepted";
  } catch {
    return false; // storage blocked: ask on each visit
  }
}

export const useChatStore = defineStore("chat", () => {
  const turns = ref<ChatTurn[]>([]);
  const auth = useAuthStore();
  const role = computed(() => auth.user?.role);
  const adultNoticeAccepted = ref(savedNotice(role.value));
  // Another role signed in: its own choice, never the previous person's.
  watch(role, (next) => { adultNoticeAccepted.value = savedNotice(next); }, { flush: "sync" });
  watch(adultNoticeAccepted, (accepted) => {
    if (!role.value) return;
    try {
      if (accepted) localStorage.setItem(noticeKey(role.value), "accepted");
      else localStorage.removeItem(noticeKey(role.value));
    } catch {
      // Not saved; the choice still applies for this visit.
    }
  });
  // Unticked in another tab: stop sending to Google from this one too.
  const followOtherTabs = (event: StorageEvent): void => {
    if (event.key === null || (role.value && event.key === noticeKey(role.value))) {
      adultNoticeAccepted.value = savedNotice(role.value);
    }
  };
  window.addEventListener("storage", followOtherTabs);
  if (getCurrentScope()) onScopeDispose(() => window.removeEventListener("storage", followOtherTabs));
  const busy = ref(false);
  const newChatError = ref("");
  let nextId = 0;
  let scope = new AbortController();

  async function send(input: string): Promise<void> {
    const text = input.trim();
    if (busy.value || !text || text.length > 500) return;
    // A picked point goes with this one message only: a follow-up needs a new click (ADR 0025).
    // It stays pending until the reply arrives, so a failed send can be tried again with it.
    const mapPick = useMapPickStore();
    const pending = mapPick.pin;
    const pin = pending ? { lat: pending.lat, lon: pending.lon } : undefined;
    const turn: ChatTurn = reactive({ id: ++nextId, text, consumed: false, ...(pin ? { mapPoint: pin } : {}) });
    turns.value.push(turn);
    busy.value = true;
    const { signal } = scope;
    try {
      const { data, error, response } = await copilotApi.POST("/messages", {
        body: { text, adult_notice_accepted: adultNoticeAccepted.value, ...(pin ? { map_point: pin } : {}) },
        signal,
      });
      if (signal.aborted) return;
      if (data) {
        turn.reply = data;
        if (pending && mapPick.pin === pending) mapPick.clearPin();
      } else {
        turn.error = messageError(response, error);
        const limit = limitOf(response);
        if (limit) turn.limit = limit;
      }
    } catch {
      if (!signal.aborted) turn.error = "Could not reach SkyhaulAI. Please try again.";
    } finally {
      if (!signal.aborted) busy.value = false;
    }
  }

  function cancel(id: number): void {
    const turn = turns.value.find((item) => item.id === id);
    if (!turn || turn.reply?.kind !== "proposal" || turn.consumed || busy.value) return;
    turn.consumed = true;
    turn.cancelled = true;
  }

  async function confirm(id: number): Promise<void> {
    const turn = turns.value.find((item) => item.id === id);
    if (!turn || turn.reply?.kind !== "proposal" || turn.consumed || busy.value) return;
    turn.consumed = true;
    if (Date.parse(turn.reply.expires_at) <= serverNow()) {
      turn.error = CHANGED;
      return;
    }
    busy.value = true;
    const { signal } = scope;
    // Fleet replies can beat this answer: the notices wait for it to group them into one summary.
    const notices = useCommandNoticesStore();
    const proposalId = turn.reply.proposal_id;
    notices.chatStarted();
    try {
      const { data, error, response } = await copilotApi.POST("/proposals/{id}/confirm", {
        params: { path: { id: proposalId } },
        signal,
      });
      if (signal.aborted) return;
      if (!data) {
        if (response.status === 404 || response.status === 409) turn.error = CHANGED;
        else if (response.status === 503 && error?.code === "chat_unavailable") {
          turn.error = "Chat is unavailable. Please ask again.";
        } else if (response.status >= 500) turn.error = UNKNOWN;
        else {
          turn.error = messageError(response, error);
          const limit = limitOf(response);
          if (limit) turn.limit = limit;
        }
        return;
      }
      turn.result = data;
      void loadPending(data);
    } catch {
      if (!signal.aborted) turn.error = UNKNOWN;
    } finally {
      notices.chatFinished(proposalId, signal.aborted ? undefined : turn.result);
      if (!signal.aborted) busy.value = false;
    }
  }

  // A socket event may beat the HTTP reply, or arrive while the browser is disconnected.
  // Look up each outstanding command by ID, even when it has fallen off the first history page.
  async function loadPending(result: Schemas["ConfirmReply"]): Promise<void> {
    const commands = useCommandsStore();
    const { signal } = scope;
    const steps = result.failed ? [...result.accepted, result.failed] : result.accepted;
    const requests: Promise<void>[] = [];
    for (const item of steps) {
      for (const id of item.command_ids ?? []) {
        const known = commands.forDrone(item.step.drone_id).find((row) => row.id === id);
        if (known && ["ACKED", "NACKED"].includes(known.status)) continue;
        requests.push(readCommand(item.step.drone_id, id, signal));
      }
    }
    await Promise.all(requests);
  }

  async function readCommand(droneId: string, id: string, signal: AbortSignal): Promise<void> {
    const commands = useCommandsStore();
    try {
      const { data } = await api.GET("/commands/{command_id}", {
        params: { path: { command_id: id } },
        signal,
      });
      if (!signal.aborted && data?.drone_id === droneId && data.id === id) commands.applyUpdate(data);
    } catch {
      // The socket can still supply the outcome. Reconnection also retries outstanding IDs.
    }
  }

  async function reloadPendingCommands(): Promise<void> {
    await Promise.all(turns.value.flatMap((turn) => turn.result ? [loadPending(turn.result)] : []));
  }

  /** New chat: the server forgets the remembered turns, then the visible thread clears. */
  async function newChat(): Promise<void> {
    if (busy.value) return;
    busy.value = true;
    newChatError.value = "";
    const { signal } = scope;
    try {
      const { response } = await copilotApi.DELETE("/conversation", { signal });
      if (signal.aborted) return;
      if (response.ok) turns.value = [];
      else newChatError.value = NEW_CHAT_FAILED;
    } catch {
      if (!signal.aborted) newChatError.value = NEW_CHAT_FAILED;
    } finally {
      if (!signal.aborted) busy.value = false;
    }
  }

  /** The drawer belongs to the shell (App.vue); a page opens it here, with a request to put in the box. */
  const drawerOpen = ref(false);
  /** Text the drawer puts in its message box when it opens, unsent. ChatPanel takes it and clears it. */
  const prefill = ref<string | null>(null);
  function openDrawer(text?: string): void {
    if (text !== undefined) prefill.value = text;
    drawerOpen.value = true;
  }

  function reset(): void {
    scope.abort();
    scope = new AbortController();
    turns.value = [];
    busy.value = false;
    newChatError.value = "";
    // The notice's acknowledgement stays: it is the person's, not the simulation's.
    useMapPickStore().clearPin();
  }
  return {
    turns,
    adultNoticeAccepted,
    busy,
    newChatError,
    drawerOpen,
    prefill,
    openDrawer,
    send,
    confirm,
    cancel,
    newChat,
    reloadPendingCommands,
    reset,
  };
});
