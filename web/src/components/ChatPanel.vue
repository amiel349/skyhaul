<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useSelectionStore } from "../stores/selection";
import { useChatStore } from "../stores/chat";
import { useMapPickStore, type Point } from "../stores/mapPick";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import ChatClarify from "./ChatClarify.vue";
import ChatProposal from "./ChatProposal.vue";
import EmptyState from "./EmptyState.vue";
import IconButton from "./IconButton.vue";
import { useNow } from "./useNow";
import SUGGESTIONS from "../chat/suggestions.json";

// `canPick` is false off the Map page: Pick on map needs the map, so it says why instead of acting.
// `changing` is set while the simulation starts or stops: a new one cannot be started then (the header menu's rule).
withDefaults(
  defineProps<{ available?: boolean; canPick?: boolean; changing?: "starting" | "stopping" | null; simulationReason?: string }>(),
  { available: true, canPick: true, changing: null, simulationReason: "" },
);
defineEmits<{ close: []; newSimulation: [] }>();
const chat = useChatStore();
const selection = useSelectionStore();
const mapPick = useMapPickStore();
const now = useNow();
const draft = ref("");
const dialog = ref<HTMLDialogElement | null>(null);
const input = ref<HTMLInputElement | null>(null);
const history = ref<HTMLElement | null>(null);
const smart = computed(() => chat.adultNoticeAccepted && status.value?.state !== "busy");
// The first-action card offers the same examples (chat/suggestions.json): only the Simple mode ones, which work in both.
const suggestions = computed(() => [...(smart.value ? SUGGESTIONS.smart : []), ...SUGGESTIONS.simple]);
const fleetLink = computed(() => selection.selectedId
  ? { name: "drone", params: { id: selection.selectedId } }
  : { name: "drones" });
const canSend = computed(() => !chat.busy && draft.value.trim().length > 0);

// The consent card stays until the visitor has chosen (Continue, or sending a message); then it is one line.
const chosen = ref(chat.adultNoticeAccepted || chat.turns.length > 0);

// What the copilot service says when its model is busy (services/copilot messages.py BUSY). The reply has
// no code or field for it (a backend change), so the English prefix is the only signal. The reply keeps
// the simple-mode answer, and the chat log announces it; so the busy line is not a live region, or a
// screen reader would hear the fact twice. Only the limit line is announced (nothing else says it).
const BUSY_PREFIX = "SkyhaulAI is busy, using simple mode";
// The v1 service returns text for a no-match response. Match only its exact canned replies.
const SIMPLE_FAILURES = new Set([
  "Chat understands simple commands only right now. Try: Send drone 1 to Azrieli Towers.",
  `${BUSY_PREFIX}. Try: Send drone 1 to Azrieli Towers.`,
]);
const needsFleetLink = (text: string): boolean => SIMPLE_FAILURES.has(text);
const clock = (ms: number): string => {
  const at = new Date(ms);
  const sameDay = at.toDateString() === new Date(now.value).toDateString();
  return sameDay
    ? at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : at.toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
};
const lastTurn = computed(() => chat.turns.at(-1));
/** A limit is shown while its time is ahead (or unknown) and it belongs to the last message. */
const limited = computed(() => {
  const limit = lastTurn.value?.limit;
  return limit !== undefined && (limit.until === null || limit.until > now.value);
});
const status = computed<{ state: string; text: string } | null>(() => {
  const turn = lastTurn.value;
  if (!turn) return null;
  const limit = turn.limit;
  if (limit && limited.value) {
    return { state: "limit", text: limit.until === null ? "Limit reached, try again later" : `Limit reached, try again at ${clock(limit.until)}` };
  }
  if (turn.reply?.kind === "text" && turn.reply.text.startsWith(BUSY_PREFIX)) {
    return { state: "busy", text: "Busy, using simple mode" };
  }
  return null;
});

function send() {
  if (!canSend.value) return;
  const message = draft.value.trim();
  draft.value = "";
  chosen.value = true;
  void chat.send(message);
}

function confirm(turnId: number) {
  input.value?.focus();
  void chat.confirm(turnId);
}

function cancel(turnId: number) {
  chat.cancel(turnId);
  input.value?.focus();
}

function newChat() {
  input.value?.focus();
  void chat.newChat();
}

// A clicked choice is the next message: memory gives the model the question it answers.
function answer(choice: string) {
  input.value?.focus();
  chosen.value = true;
  void chat.send(choice);
}

function choose(text: string) {
  draft.value = text;
  input.value?.focus();
}

function coordinates({ lat, lon }: Point): string {
  return `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
}

// Beside the page, not over it: the header and the map stay usable, including the alerts splitter.
// It steps aside while a point is picked, and comes back after.
async function showDrawer(): Promise<void> {
  const element = dialog.value;
  if (!element || element.open) return;
  element.show();
  await nextTick();
  (input.value ?? element).focus();
}
onMounted(showDrawer);
// A request someone chose before the drawer opened (the first-action card): in the box, not sent.
watch(
  () => chat.prefill,
  (text) => {
    if (text === null) return;
    draft.value = text;
    chat.prefill = null;
  },
  { immediate: true },
);
watch(
  () => mapPick.pinning,
  (pinning) => {
    if (pinning) dialog.value?.close();
    else showDrawer();
  },
);
// close() before the element is removed, so a dialog never leaves the page inert.
onBeforeUnmount(() => {
  dialog.value?.close();
  mapPick.clearPin();
});
watch(
  () => [chat.turns.length, chat.busy],
  () => {
    if (history.value) history.value.scrollTop = history.value.scrollHeight;
  },
  { flush: "post" },
);
</script>

<template>
  <dialog
    id="skyhaul-chat-panel"
    ref="dialog"
    class="drawer"
    aria-label="Ask SkyhaulAI"
    tabindex="-1"
    @cancel.prevent="$emit('close')"
    @keydown.esc.prevent="$emit('close')"
  >
    <header>
      <div class="title">
        <span
          class="mark"
          aria-hidden="true"
        ><AppIcon
          name="spark"
          :size="20"
        /></span>
        <h2>SkyhaulAI</h2>
      </div>
      <div class="actions">
        <AppButton
          v-if="available"
          variant="ghost"
          size="sm"
          :disabled="chat.busy"
          data-testid="chat-new"
          @click="newChat"
        >
          <template #icon>
            <AppIcon name="plus" />
          </template>
          New chat
        </AppButton>
        <IconButton
          icon="close"
          label="Close chat"
          data-testid="chat-close"
          @click="$emit('close')"
        />
      </div>
    </header>
    <div
      v-if="!available"
      class="history"
    >
      <EmptyState
        icon="spark"
        :text="changing === 'starting'
          ? 'Simulation is starting… Chat opens when it is running.'
          : changing === 'stopping'
            ? 'Simulation is stopping… Start a new one when it has stopped.'
            : 'Chat works with your own running simulation.'"
        testid="chat-unavailable"
      >
        <AppButton
          v-if="!changing"
          variant="primary"
          :disabled="Boolean(simulationReason)"
          :reason="simulationReason"
          data-testid="chat-new-simulation"
          @click="$emit('newSimulation')"
        >
          New simulation
        </AppButton>
      </EmptyState>
    </div>
    <div
      v-else
      ref="history"
      class="history"
    >
      <section
        v-if="!chosen"
        class="notice"
        aria-label="Google data notice"
        data-testid="chat-consent"
      >
        <p>With your permission, SkyhaulAI may send your messages and your sandbox data, including drone positions and mission names, to Google. People at Google may read them. Chat remembers your last messages for 15 minutes; New chat clears them. Keep personal information out of chat and mission names.</p>
        <label>
          <input
            v-model="chat.adultNoticeAccepted"
            type="checkbox"
          >
          I’m 18 or older and agree to send messages and sandbox data to Google.
        </label>
        <p class="muted">
          Leave unchecked to use simple commands only.
        </p>
        <AppButton
          size="sm"
          data-testid="chat-consent-continue"
          @click="chosen = true"
        >
          Continue
        </AppButton>
      </section>
      <p
        v-else
        class="mode"
        data-testid="chat-mode"
      >
        <span>{{ chat.adultNoticeAccepted ? "Smart mode (Google)" : "Simple mode" }}</span>
        <span aria-hidden="true">·</span>
        <AppButton
          variant="ghost"
          size="sm"
          data-testid="chat-mode-change"
          @click="chosen = false"
        >
          Change
        </AppButton>
      </p>
      <div
        v-if="!chat.turns.length"
        class="chips"
        role="group"
        aria-label="Suggested messages"
      >
        <AppButton
          v-for="suggestion in suggestions"
          :key="suggestion"
          size="sm"
          @click="choose(suggestion)"
        >
          {{ suggestion }}
        </AppButton>
      </div>
      <p
        v-if="chat.newChatError"
        class="failure"
        role="alert"
      >
        {{ chat.newChatError }}
      </p>
      <div
        role="log"
        aria-label="Chat messages"
      >
        <article
          v-for="turn in chat.turns"
          :key="turn.id"
          class="turn"
        >
          <p class="message visitor">
            <b>You</b>{{ turn.text }}<small
              v-if="turn.mapPoint"
              class="pinned"
            >Map pin {{ coordinates(turn.mapPoint) }}</small>
          </p>
          <p
            v-if="turn.reply?.kind === 'text'"
            class="message"
          >
            <b>SkyhaulAI</b>{{ needsFleetLink(turn.reply.text) ? "Simple mode can propose flight actions. For battery, position and flight state, open the fleet." : turn.reply.text }}
            <RouterLink
              v-if="needsFleetLink(turn.reply.text)"
              :to="fleetLink"
              @click="$emit('close')"
            >{{ selection.selectedId ? "Inspect selected aircraft" : "Open fleet" }}</RouterLink>
          </p>
          <ChatClarify
            v-if="turn.reply?.kind === 'text' && turn.reply.clarify && turn === chat.turns.at(-1)"
            :choices="turn.reply.clarify.choices"
            :disabled="chat.busy"
            @choose="answer"
          />
          <ChatProposal
            v-if="turn.reply?.kind === 'proposal'"
            :proposal="turn.reply"
            :result="turn.result"
            :consumed="turn.consumed"
            :cancelled="turn.cancelled"
            :failed="Boolean(turn.error)"
            :busy="chat.busy"
            @confirm="confirm(turn.id)"
            @cancel="cancel(turn.id)"
          />
          <!-- A limit that still holds is said once, in the status line above the composer. -->
          <p
            v-if="turn.error && !(turn.limit && turn === lastTurn && limited)"
            class="failure"
            role="alert"
          >
            {{ turn.error }}
          </p>
        </article>
      </div>
    </div>
    <!-- The bottom of the drawer: the message form while a simulation runs, and always the AI notice. -->
    <div class="bottom">
      <form
        v-if="available"
        @submit.prevent="send"
      >
        <div
          aria-live="polite"
          data-testid="chat-status-live"
        >
          <p
            v-if="status?.state === 'limit'"
            class="status-line"
            data-state="limit"
            data-testid="chat-status"
          >
            <AppIcon name="alert" />{{ status.text }}
          </p>
        </div>
        <p
          v-if="status?.state === 'busy'"
          class="status-line"
          data-state="busy"
          data-testid="chat-status"
        >
          <AppIcon name="alert" />{{ status.text }}
        </p>
        <div
          v-if="mapPick.pin"
          class="attachment"
          role="status"
          data-testid="chat-pin"
        >
          <AppIcon name="pin" />
          <span>Map pin {{ coordinates(mapPick.pin) }}</span>
          <IconButton
            icon="close"
            label="Remove pin"
            data-testid="chat-pin-remove"
            @click="mapPick.clearPin()"
          />
        </div>
        <label
          class="sr"
          for="chat-message"
        >Message</label>
        <div class="composer">
          <IconButton
            v-if="canPick"
            icon="crosshair"
            class="pick-blocked"
            label="Pick on map"
            :disabled="chat.busy"
            data-testid="chat-pick"
            @click="mapPick.startPin()"
          />
          <AppButton
            v-else
            class="pick-blocked"
            variant="ghost"
            size="sm"
            aria-label="Pick on map"
            disabled
            reason="Pick on map works on the Map page"
            data-testid="chat-pick"
          >
            <template #icon>
              <AppIcon name="crosshair" />
            </template>
          </AppButton>
          <input
            id="chat-message"
            ref="input"
            v-model="draft"
            type="text"
            maxlength="500"
            autocomplete="off"
            :placeholder="smart ? 'Ask about your fleet' : 'Describe a flight action'"
            aria-describedby="chat-ai-notice"
          >
          <AppButton
            class="send"
            type="submit"
            variant="primary"
            size="sm"
            aria-label="Send"
            :disabled="!canSend"
            :loading="chat.busy"
            data-testid="chat-send"
          >
            <template #icon>
              <AppIcon name="send" />
            </template>
          </AppButton>
        </div>
      </form>
      <!-- Owner's rule: always shown, in both modes and with no simulation; never folded or dismissed. -->
      <p
        id="chat-ai-notice"
        class="ai-notice"
        data-testid="chat-ai-notice"
      >
        SkyhaulAI is an AI assistant and can make mistakes.
      </p>
    </div>
  </dialog>
</template>

<style scoped>
.drawer {
  /* The shell places this over the page, under the header and the idle banner. */
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  left: auto;
  z-index: 1000;
  width: min(100%, 420px);
  height: auto;
  max-width: none;
  max-height: none;
  margin: 0;
  padding: 0;
  border: 0;
  box-sizing: border-box;
  overflow: hidden;
  overflow-wrap: anywhere;
}
/* A phone's page is stacked and much longer than the screen, so a drawer as tall as the page would put the
   message box below the screen. Under 1000 px it sticks under the header and the idle warning (which sticks
   too) instead, exactly the rest of the screen tall; the negative margin keeps it over the page rather than
   pushing the page down. */
@media (max-width: 1000px) {
  .drawer {
    --drawer-top: calc(var(--topbar-h) + var(--idle-banner-h, 0px));

    position: sticky;
    top: var(--drawer-top);
    bottom: auto;
    align-self: flex-end;
    height: calc(100dvh - var(--drawer-top));
    margin-bottom: calc(var(--drawer-top) - 100dvh);
  }
}
.drawer[open] {
  display: flex;
  flex-direction: column;
  border-inline-start: 1px solid var(--line);
  background: var(--panel);
  color: var(--ink);
}
header { padding: var(--space-3) var(--space-4); }
header { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); border-bottom: 1px solid var(--line); }
.title { display: flex; align-items: center; gap: var(--space-2); min-width: 0; }
.mark {
  display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px;
  color: var(--accent); background: var(--accent-soft); border-radius: var(--radius-md);
}
h2 { margin: 0; font-size: var(--text-lg); font-weight: 600; }
.actions { display: flex; align-items: center; gap: var(--space-1); }
.history { flex: 1; min-height: 0; overflow-y: auto; padding: var(--space-4); }
p { margin: 0; }
.notice { display: grid; gap: var(--space-2); justify-items: start; font-size: var(--text-sm); padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-lg); }
.notice label { display: flex; align-items: baseline; gap: var(--space-2); }
.notice input { margin: 0; accent-color: var(--accent); }
.muted { color: var(--muted); }
.mode { display: flex; align-items: center; gap: var(--space-1); font-size: var(--text-sm); color: var(--muted); }
.chips { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-4); }
.turn { display: grid; gap: var(--space-2); padding-top: var(--space-3); }
.message { white-space: pre-wrap; }
.message b { display: block; font-size: var(--text-xs); color: var(--muted); }
.visitor { justify-self: end; border-radius: var(--radius-lg); padding: var(--space-2) var(--space-3); background: var(--accent-soft); }
.failure { color: var(--warn); }
/* A short bottom padding: the AI notice under it closes the area. */
form { display: flex; flex-direction: column; padding: var(--space-3) var(--space-4) var(--space-1); }
.bottom { flex: none; border-top: 1px solid var(--line); }
.ai-notice { margin: 0; padding: 0 var(--space-4) var(--space-3); color: var(--muted); font-size: var(--text-xs); }
/* With no simulation there is no form above it. */
.ai-notice:first-child { padding-top: var(--space-3); }
.status-line {
  display: flex; margin-bottom: var(--space-2); align-items: center; gap: var(--space-2); padding: var(--space-1) var(--space-2);
  font-size: var(--text-sm); color: var(--warn); background: var(--tint-warn); border-radius: var(--radius-md);
}
.attachment {
  display: flex; align-items: center; gap: var(--space-2); align-self: flex-start; max-width: 100%; margin-bottom: var(--space-2);
  padding: 0 var(--space-1) 0 var(--space-2); font-size: var(--text-xs); color: var(--ink);
  background: var(--tint-accent); border-radius: var(--radius-sm);
}
.pinned { display: block; font-size: var(--text-xs); color: var(--muted); }
.sr {
  position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0; overflow: hidden;
  clip-path: inset(50%); white-space: nowrap;
}
.composer { display: flex; align-items: center; gap: var(--space-2); }
.composer input {
  min-width: 0; flex: 1; height: 32px; padding: 0 var(--space-2); border: 1px solid var(--control-line);
  border-radius: var(--radius-md); background: var(--panel-2); color: var(--ink); font: inherit;
}
.composer input:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
.pick-blocked { width: 28px; padding: 0; color: var(--muted); }
.send { width: 32px; height: 32px; padding: 0; }
</style>
