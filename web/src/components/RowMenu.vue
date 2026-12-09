<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, useId, watch } from "vue";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import IconButton from "./IconButton.vue";

// The ⋯ menu of a row: rare and destructive actions (Delete, Remove) live here, not in the row.
// With `text` the button is a labelled "Abort ▾" instead of the ⋯ icon, for a choice of one action.
// Keyboard: Enter, Space or ArrowDown on the button opens it on the first item (ArrowUp on the last),
// arrows, Home and End move, Escape closes and returns focus to the button, Tab closes.
export interface RowMenuItem {
  key: string;
  label: string;
  tone?: "danger";
  disabled?: boolean;
  /** Why it is disabled. Shown under the label, and the item keeps keyboard focus (`aria-disabled`). */
  reason?: string;
}

const props = withDefaults(
  defineProps<{
    /** Names the button: "More actions for Drone 3". */
    label: string;
    items: RowMenuItem[];
    testid?: string;
    /** Draws a labelled button with a chevron instead of the ⋯ icon. `label` stays its accessible name. */
    text?: string;
    /** The look of the labelled button. */
    variant?: "secondary" | "ghost" | "danger";
    disabled?: boolean;
  }>(),
  { testid: "row-menu", text: undefined, variant: "secondary", disabled: false },
);
const emit = defineEmits<{ select: [key: string] }>();

const menuId = useId();
const open = ref(false);
const root = ref<HTMLElement | null>(null);
const trigger = ref<InstanceType<typeof IconButton> | InstanceType<typeof AppButton> | null>(null);
const itemEls = ref<HTMLButtonElement[]>([]);
const menuEl = ref<HTMLElement | null>(null);
/** The menu is drawn `fixed` from the button's box, so a table's or panel's scroll box never clips it. */
const place = ref<Record<string, string>>({});

function placeMenu(): void {
  const box = root.value?.getBoundingClientRect();
  if (!box) return;
  const height = menuEl.value?.offsetHeight ?? 0;
  const below = window.innerHeight - box.bottom;
  // Right-aligned to the button, but never past the left edge of the window (a long item text, a button at the far left).
  const width = menuEl.value?.offsetWidth ?? 0;
  const right = `${Math.max(0, Math.min(window.innerWidth - box.right, window.innerWidth - width - 8))}px`;
  // Under the button, or above it when there is no room below and more above.
  place.value =
    below < height + 8 && box.top > below
      ? { bottom: `${window.innerHeight - box.top + 4}px`, right }
      : { top: `${box.bottom + 4}px`, right };
}
const closeOnScroll = (): void => close(false);

async function openAt(position: "first" | "last"): Promise<void> {
  open.value = true;
  await nextTick();
  placeMenu();
  // Focus only once the menu sits where it was placed: an unplaced fixed menu is below the fold and focus would scroll
  // the page, which closes the menu.
  await nextTick();
  const last = itemEls.value.length - 1;
  itemEls.value[position === "first" ? 0 : last]?.focus({ preventScroll: true });
}

function close(returnFocus: boolean): void {
  open.value = false;
  if (returnFocus) (trigger.value?.$el as HTMLElement | undefined)?.focus();
}

function onTriggerClick(): void {
  if (open.value) close(false);
  else void openAt("first");
}

function onTriggerKeydown(event: KeyboardEvent): void {
  if (event.key === "ArrowDown") {
    event.preventDefault();
    void openAt("first");
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    void openAt("last");
  }
}

function move(from: number, step: number): void {
  const count = itemEls.value.length;
  itemEls.value[(from + step + count) % count]?.focus();
}

function onMenuKeydown(event: KeyboardEvent): void {
  const index = itemEls.value.findIndex((el) => el === document.activeElement);
  switch (event.key) {
    case "ArrowDown":
      move(index, 1);
      break;
    case "ArrowUp":
      move(index, -1);
      break;
    case "Home":
      itemEls.value[0]?.focus();
      break;
    case "End":
      itemEls.value[itemEls.value.length - 1]?.focus();
      break;
    case "Escape":
      // Stop here: a dialog or drawer around the row must not close with it.
      event.stopPropagation();
      close(true);
      break;
    case "Tab":
      close(false);
      return;
    default:
      return;
  }
  event.preventDefault();
}

function choose(item: RowMenuItem): void {
  if (item.disabled) return;
  emit("select", item.key);
  close(true);
}

function onDocumentPointerDown(event: PointerEvent): void {
  if (!root.value?.contains(event.target as Node)) close(false);
}
function listen(on: boolean): void {
  const toggle = on ? document.addEventListener : document.removeEventListener;
  toggle.call(document, "pointerdown", onDocumentPointerDown as EventListener, true);
  // A fixed menu would be left behind by a scroll or a resize: close it.
  const toggleWindow = on ? window.addEventListener : window.removeEventListener;
  toggleWindow.call(window, "scroll", closeOnScroll, true);
  toggleWindow.call(window, "resize", closeOnScroll);
}
watch(open, listen);
onBeforeUnmount(() => listen(false));
</script>

<template>
  <span
    ref="root"
    class="row-menu"
  >
    <AppButton
      v-if="text"
      ref="trigger"
      size="sm"
      :variant="variant"
      :disabled="disabled"
      :aria-label="label"
      aria-haspopup="menu"
      :aria-expanded="open"
      :aria-controls="open ? menuId : undefined"
      :data-testid="testid"
      @click="onTriggerClick"
      @keydown="onTriggerKeydown"
    >
      {{ text }}
      <template #icon>
        <AppIcon name="chevron" />
      </template>
    </AppButton>
    <IconButton
      v-else
      ref="trigger"
      icon="more"
      :label="label"
      :tooltip="!open"
      :disabled="disabled"
      aria-haspopup="menu"
      :aria-expanded="open"
      :aria-controls="open ? menuId : undefined"
      :data-testid="testid"
      @click="onTriggerClick"
      @keydown="onTriggerKeydown"
    />
    <div
      v-if="open"
      :id="menuId"
      ref="menuEl"
      class="menu"
      :style="place"
      role="menu"
      :aria-label="label"
      :data-testid="`${testid}-list`"
      @keydown="onMenuKeydown"
    >
      <button
        v-for="item in props.items"
        :key="item.key"
        ref="itemEls"
        type="button"
        role="menuitem"
        class="item"
        :class="{ danger: item.tone === 'danger' }"
        tabindex="-1"
        :aria-disabled="item.disabled ? 'true' : undefined"
        :data-testid="`${testid}-item-${item.key}`"
        @click="choose(item)"
      >
        <span>{{ item.label }}</span>
        <span
          v-if="item.disabled && item.reason"
          class="reason"
        >{{ item.reason }}</span>
      </button>
    </div>
  </span>
</template>

<style scoped>
.row-menu {
  position: relative;
  display: inline-flex;
}
.menu {
  position: fixed;
  z-index: 30;
  display: flex;
  flex-direction: column;
  min-width: 160px;
  max-width: min(260px, calc(100vw - 16px));
  padding: var(--space-1);
  background: var(--panel);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
.item {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: var(--space-2) var(--space-3);
  font: inherit;
  font-size: var(--text-sm);
  color: var(--ink);
  text-align: left;
  background: transparent;
  border: 0;
  border-radius: var(--radius-md);
  cursor: pointer;
}
.item:hover,
.item:focus-visible {
  background: var(--hover);
}
.item:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: -2px;
}
.item.danger {
  color: var(--crit);
}
.item[aria-disabled="true"] {
  color: var(--muted);
  cursor: not-allowed;
}
.reason {
  font-size: var(--text-xs);
  color: var(--muted);
}
</style>
