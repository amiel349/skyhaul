<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useChatStore } from "../stores/chat";
import { useMapPickStore, type Point } from "../stores/mapPick";
import AppButton from "./AppButton.vue";
import ChatClarify from "./ChatClarify.vue";
import ChatProposal from "./ChatProposal.vue";

// `canPick` is false off the Map page: Pick on map needs the map, so it says why instead of acting.
withDefaults(defineProps<{ available?: boolean; canPick?: boolean }>(), { available: true, canPick: true });
defineEmits<{ close: [] }>();
const chat = useChatStore();
const mapPick = useMapPickStore();
const draft = ref("");
const dialog = ref<HTMLDialogElement | null>(null);
const input = ref<HTMLInputElement | null>(null);
const history = ref<HTMLElement | null>(null);
const suggestions = ["Where is drone 1?", "List places", "Send drone 1 to Azrieli Towers"];
const canSend = computed(() => !chat.busy && draft.value.trim().length > 0);

function send() {
  if (!canSend.value) return;
  const message = draft.value.trim();
  draft.value = "";
  void chat.send(message);
}

function confirm(turnId: number) {
  input.value?.focus();
  void chat.confirm(turnId);
}

function newChat() {
  input.value?.focus();
  void chat.newChat();
}

// A clicked choice is the next message: memory gives the model the question it answers.
function answer(choice: string) {
  input.value?.focus();
  void chat.send(choice);
}

function choose(text: string) {
  draft.value = text;
  input.value?.focus();
}

function coordinates({ lat, lon }: Point): string {
  return `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
}

onMounted(() => {
  dialog.value?.showModal();
  input.value?.focus();
});
// The modal drawer covers the map: it steps aside while the point is picked, and comes back after.
watch(
  () => mapPick.pinning,
  (pinning) => {
    if (pinning) dialog.value?.close();
    else if (dialog.value && !dialog.value.open) {
      dialog.value.showModal();
      input.value?.focus();
    }
  },
);
// Closing chat drops a point that no message carried.
onBeforeUnmount(() => mapPick.clearPin());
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
    @cancel.prevent="$emit('close')"
  >
    <header>
      <h2>Ask SkyhaulAI</h2>
      <div class="actions">
        <AppButton
          v-if="available"
          variant="ghost"
          size="sm"
          :disabled="chat.busy"
          @click="newChat"
        >
          New chat
        </AppButton>
        <AppButton
          variant="ghost"
          size="sm"
          aria-label="Close chat"
          @click="$emit('close')"
        >
          Close
        </AppButton>
      </div>
    </header>
    <p
      v-if="!available"
      class="history unavailable"
      role="status"
    >
      Chat works with your own running simulation. Start one with New simulation in the top bar, then ask again.
    </p>
    <div
      v-else
      ref="history"
      class="history"
    >
      <section
        class="notice"
        aria-label="Google data notice"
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
      </section>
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
            <b>SkyhaulAI</b>{{ turn.reply.text }}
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
            :busy="chat.busy"
            @confirm="confirm(turn.id)"
          />
          <p
            v-if="turn.error"
            class="failure"
            role="alert"
          >
            {{ turn.error }}
          </p>
        </article>
      </div>
    </div>
    <form
      v-if="available"
      @submit.prevent="send"
    >
      <label for="chat-message">Message</label>
      <div class="composer">
        <input
          id="chat-message"
          ref="input"
          v-model="draft"
          type="text"
          maxlength="500"
          autocomplete="off"
          placeholder="Ask about your fleet"
        >
        <AppButton
          type="submit"
          variant="primary"
          :disabled="!canSend"
          :loading="chat.busy"
        >
          Send
        </AppButton>
      </div>
      <div class="pin">
        <template v-if="mapPick.pin">
          <span role="status">Map pin {{ coordinates(mapPick.pin) }} goes with your next message.</span>
          <AppButton
            variant="ghost"
            size="sm"
            @click="mapPick.clearPin()"
          >
            Remove pin
          </AppButton>
        </template>
        <AppButton
          v-else
          variant="ghost"
          size="sm"
          :disabled="chat.busy || !canPick"
          :reason="canPick ? undefined : 'Pick on map works on the Map page'"
          @click="mapPick.startPin()"
        >
          Pick on map
        </AppButton>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
.drawer {
  position: fixed;
  inset: 0 0 0 auto;
  width: min(100%, 420px);
  height: 100%;
  max-width: none;
  max-height: none;
  margin: 0;
  padding: 0;
  border: 0;
  box-sizing: border-box;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.drawer[open] {
  display: flex;
  flex-direction: column;
  border-inline-start: 1px solid var(--line);
  background: var(--panel);
  color: var(--ink);
}
.drawer::backdrop { background: var(--scrim); }
header, form { padding: 14px 16px; }
header { display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--line); }
h2 { margin: 0; font-size: var(--text-lg); }
.actions { display: flex; gap: 6px; }
.history { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; }
p { margin: 0; }
.notice { font-size: var(--text-sm); padding: 12px; border: 1px solid var(--line); border-radius: var(--radius-md); }
.notice label { display: flex; align-items: baseline; gap: 8px; margin: 8px 0 2px; }
.notice input { margin: 0; accent-color: var(--accent); }
.muted { color: var(--muted); }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 16px; }
.turn { display: grid; gap: 8px; padding-top: 14px; }
.message { white-space: pre-wrap; }
.message b { display: block; font-size: var(--text-xs); color: var(--muted); }
.visitor { justify-self: end; border-radius: var(--radius-md); padding: 8px 12px; background: var(--accent-soft); }
.failure { color: var(--warn); }
form { border-top: 1px solid var(--line); }
form label { display: block; font-weight: 600; font-size: var(--text-xs); margin-bottom: 5px; }
.pin { display: flex; align-items: center; gap: 8px; margin-top: 6px; font-size: var(--text-xs); color: var(--muted); }
.pinned { display: block; font-size: var(--text-xs); color: var(--muted); }
.composer { display: flex; align-items: center; gap: 8px; }
.composer input {
  min-width: 0; flex: 1; height: 32px; padding: 0 8px; border: 1px solid var(--control-line);
  border-radius: var(--radius-md); background: var(--panel-2); color: var(--ink); font: inherit;
}
</style>
