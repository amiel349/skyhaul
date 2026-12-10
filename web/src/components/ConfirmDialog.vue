<script setup lang="ts">
import { nextTick, onMounted, ref, useId, watch } from "vue";
import AppButton from "./AppButton.vue";

const props = withDefaults(
  defineProps<{
    open: boolean;
    title: string;
    confirmLabel?: string;
    /** "danger" (the default) for what cannot be undone. */
    confirmVariant?: "primary" | "danger";
    /** Nothing to confirm (yet); Cancel still works. */
    confirmDisabled?: boolean;
    /** The confirmed action is running: no second confirm, and no cancel that would not cancel it. */
    busy?: boolean;
    testid?: string;
  }>(),
  { confirmLabel: "Confirm", confirmVariant: "danger", confirmDisabled: false, busy: false, testid: "confirm-dialog" },
);
const emit = defineEmits<{ confirm: []; cancel: [] }>();

const id = useId();
const titleId = `${id}-title`;
const bodyId = `${id}-body`;
const dialog = ref<HTMLDialogElement | null>(null);
const actions = ref<HTMLElement | null>(null);
let trigger: HTMLElement | null = null;
/** A click counts as outside only if it also started there (not a text selection dragged out). */
let pressedOutside = false;

async function sync(open: boolean): Promise<void> {
  const element = dialog.value;
  if (!element || element.open === open) return;
  if (open) {
    trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    element.showModal();
    await nextTick();
    // Cancel is the first button: the safe choice has the focus. Content may name its own first control
    // (an `autofocus` input, for a dialog that asks for text).
    const first = element.querySelector<HTMLElement>("[autofocus]") ?? actions.value?.querySelector("button");
    first?.focus();
  } else {
    element.close();
    if (trigger?.isConnected) trigger.focus();
    trigger = null;
  }
}
onMounted(() => void sync(props.open));
// After the DOM update, so a trigger that was disabled while we worked can take the focus again.
watch(
  () => props.open,
  (open) => void sync(open),
  { flush: "post" },
);

function cancel(): void {
  if (!props.busy) emit("cancel");
}

// The browser may close a modal dialog by itself (a repeated Escape): tell the owner, never as a confirm.
function onNativeClose(): void {
  if (props.open && !dialog.value?.open) emit("cancel");
}

function onPointerdown(event: PointerEvent): void {
  pressedOutside = event.target === dialog.value;
}

function onClick(event: MouseEvent): void {
  // The content fills the dialog box, so only the backdrop has the dialog itself as the target.
  if (pressedOutside && event.target === dialog.value) cancel();
}
</script>

<template>
  <dialog
    ref="dialog"
    class="dialog"
    :aria-labelledby="titleId"
    :aria-describedby="bodyId"
    :data-testid="testid"
    @cancel.prevent="cancel"
    @close="onNativeClose"
    @pointerdown="onPointerdown"
    @click="onClick"
  >
    <div
      v-if="open"
      class="content"
    >
      <h3 :id="titleId">
        {{ title }}
      </h3>
      <div :id="bodyId">
        <slot />
      </div>
      <div
        ref="actions"
        class="actions"
      >
        <AppButton
          variant="ghost"
          :disabled="busy"
          :data-testid="`${testid}-cancel`"
          @click="cancel"
        >
          Cancel
        </AppButton>
        <AppButton
          :variant="confirmVariant"
          :solid="confirmVariant === 'danger'"
          :loading="busy"
          :disabled="confirmDisabled"
          :data-testid="`${testid}-confirm`"
          @click="emit('confirm')"
        >
          {{ confirmLabel }}
        </AppButton>
      </div>
    </div>
  </dialog>
</template>

<style scoped>
.dialog {
  width: min(420px, calc(100vw - 32px));
  padding: 0;
  background: var(--panel);
  color: var(--ink);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
  overflow-wrap: anywhere;
}
.dialog::backdrop {
  background: var(--scrim);
}
.content {
  padding: 16px 18px;
}
h3 {
  margin: 0 0 8px;
  font-size: var(--text-lg);
}
.actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 16px;
}
</style>
