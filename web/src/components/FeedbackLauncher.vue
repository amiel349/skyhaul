<script setup lang="ts">
// The header's Send feedback button and its dialog (issue 230): an optional 1-5 rating and a message. The
// app adds what it knows (page, version, copilot mode, simulation state); nothing that names the sender.
import { storeToRefs } from "pinia";
import { computed, ref, useId } from "vue";
import { useRoute } from "vue-router";
import { useChatStore } from "../stores/chat";
import { MESSAGE_MAX, RATINGS, messageLength, useFeedbackStore, type FeedbackContext } from "../stores/feedback";
import { useSandboxStore } from "../stores/sandbox";
import ConfirmDialog from "./ConfirmDialog.vue";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import AppTooltip from "./AppTooltip.vue";
import SegmentedControl from "./SegmentedControl.vue";

const THANKS_MS = 5000;

const feedback = useFeedbackStore();
const route = useRoute();
const chat = useChatStore();
const sandbox = useSandboxStore();

const id = useId();
const open = ref(false);
// The draft is the store's, so it outlives this component: see the store.
const { draftRating: rating, draftMessage: message } = storeToRefs(feedback);
const sending = ref(false);
const error = ref<string | null>(null);
const thanks = ref(false);
let thanksTimer: ReturnType<typeof setTimeout> | undefined;

const options = RATINGS.map((value) => ({ value, label: value }));
const count = computed(() => messageLength(message.value));
const tooLong = computed(() => count.value > MESSAGE_MAX);
const empty = computed(() => rating.value === "" && message.value.trim() === "");

function context(): FeedbackContext {
  const version: unknown = import.meta.env.VITE_APP_VERSION;
  return {
    ...(typeof route.name === "string" ? { route: route.name } : {}),
    ...(typeof version === "string" && version !== "" ? { app_version: version } : {}),
    copilot_mode: chat.adultNoticeAccepted ? "gemini" : "simple",
    ...(sandbox.sandbox ? { sandbox_state: sandbox.sandbox.state } : {}),
  };
}

function start(): void {
  error.value = null;
  open.value = true;
}

// Cancel keeps what was typed, so a second open carries on where the user stopped.
function cancel(): void {
  open.value = false;
}

async function submit(): Promise<void> {
  if (empty.value || tooLong.value || sending.value) return;
  sending.value = true;
  error.value = null;
  const result = await feedback.send(rating.value === "" ? null : Number(rating.value), message.value, context());
  sending.value = false;
  if (!result.ok) {
    error.value = result.message; // the text stays, so nothing typed is lost
    return;
  }
  rating.value = "";
  message.value = "";
  open.value = false;
  thanks.value = true;
  clearTimeout(thanksTimer);
  thanksTimer = setTimeout(() => (thanks.value = false), THANKS_MS);
}
</script>

<template>
  <div class="feedback">
    <AppTooltip
      class="open-tip"
      text="Send feedback"
    >
      <AppButton
        variant="ghost"
        class="open"
        aria-label="Send feedback"
        data-testid="feedback-open"
        @click="start"
      >
        <template #icon>
          <AppIcon
            name="message"
            :size="16"
          />
        </template>
        <span class="open-label">Feedback</span>
      </AppButton>
    </AppTooltip>
    <p
      class="thanks"
      role="status"
      data-testid="feedback-thanks"
    >
      {{ thanks ? "Thanks, sent." : "" }}
    </p>
    <ConfirmDialog
      :open="open"
      title="Send feedback"
      confirm-label="Send"
      confirm-variant="primary"
      :confirm-disabled="empty || tooLong"
      :busy="sending"
      testid="feedback-dialog"
      @confirm="submit"
      @cancel="cancel"
    >
      <div class="body">
        <div class="field">
          <span
            :id="`${id}-rating`"
            class="label"
          >Rating (optional, 5 is best)</span>
          <SegmentedControl
            v-model="rating"
            :options="options"
            label="Rating"
          />
        </div>
        <div class="field">
          <label
            :for="`${id}-message`"
            class="label"
          >Message</label>
          <textarea
            :id="`${id}-message`"
            v-model="message"
            autofocus
            rows="5"
            :aria-describedby="`${id}-count ${id}-note`"
            :aria-invalid="tooLong"
            data-testid="feedback-message"
          />
          <span
            :id="`${id}-count`"
            class="count"
            :class="{ over: tooLong }"
          >{{ count }} / {{ MESSAGE_MAX }}</span>
        </div>
        <p
          :id="`${id}-note`"
          class="note"
        >
          Please don't include personal details.
        </p>
        <p
          v-if="error"
          class="error"
          role="alert"
          data-testid="feedback-error"
        >
          {{ error }}
        </p>
      </div>
    </ConfirmDialog>
  </div>
</template>

<style scoped>
/* Wide, the button says "Feedback" so visitors notice it. Under 1280 px it drops the text (the header has
   no room for it beside the Ask SkyhaulAI label and the long offline badge) and is a 28 px icon button (the size of IconButton); under
   1100 px, where the Ask SkyhaulAI launcher drops its text too, a 44 px touch target. The same element keeps its
   name and a tooltip. Pure CSS, so a focused button keeps the focus when the window crosses a line. */
@media (max-width: 1279px) {
  .open.btn {
    width: 28px;
    height: 28px;
    padding: 0;
  }
  .open-label {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
}
@media (max-width: 1099px) {
  .open.btn {
    width: 44px;
    height: 44px;
  }
}
/* Wide, the label says it already: no tooltip. */
@media (min-width: 1280px) {
  .open-tip :deep(.tip) {
    display: none !important;
  }
}
.feedback {
  position: relative;
  display: flex;
  align-items: center;
}
.thanks {
  position: absolute;
  top: calc(100% + var(--space-2));
  right: 0;
  margin: 0;
  white-space: nowrap;
  color: var(--ok);
  font-size: var(--text-sm);
}
.thanks:empty {
  display: none;
}
.body {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.field {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-1);
}
.label {
  font-size: var(--text-sm);
  font-weight: 600;
}
textarea {
  box-sizing: border-box;
  width: 100%;
  resize: vertical;
  padding: var(--space-2);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  background: var(--bg);
  color: var(--ink);
  font: inherit;
  font-size: var(--text-md);
}
.count {
  align-self: flex-end;
  color: var(--muted);
  font-size: var(--text-xs);
}
.count.over {
  color: var(--crit);
}
.note {
  margin: 0;
  color: var(--muted);
  font-size: var(--text-sm);
}
.error {
  margin: 0;
  color: var(--crit);
  font-size: var(--text-sm);
}
</style>
