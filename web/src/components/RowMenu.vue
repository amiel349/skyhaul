<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, useId, watch } from "vue";
import IconButton from "./IconButton.vue";

// The ⋯ menu of a row: rare and destructive actions (Delete, Remove) live here, not in the row.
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
  }>(),
  { testid: "row-menu" },
);
const emit = defineEmits<{ select: [key: string] }>();

const menuId = useId();
const open = ref(false);
const root = ref<HTMLElement | null>(null);
const trigger = ref<InstanceType<typeof IconButton> | null>(null);
const itemEls = ref<HTMLButtonElement[]>([]);

async function openAt(position: "first" | "last"): Promise<void> {
  open.value = true;
  await nextTick();
  const last = itemEls.value.length - 1;
  itemEls.value[position === "first" ? 0 : last]?.focus();
}

function close(returnFocus: boolean): void {
  open.value = false;
  if (returnFocus) trigger.value?.focus();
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
watch(open, (isOpen) => {
  if (isOpen) document.addEventListener("pointerdown", onDocumentPointerDown, true);
  else document.removeEventListener("pointerdown", onDocumentPointerDown, true);
});
onBeforeUnmount(() => document.removeEventListener("pointerdown", onDocumentPointerDown, true));
</script>

<template>
  <span
    ref="root"
    class="row-menu"
  >
    <IconButton
      ref="trigger"
      icon="more"
      :label="label"
      :tooltip="!open"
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
      class="menu"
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
  position: absolute;
  top: calc(100% + var(--space-1));
  right: 0;
  z-index: 30;
  display: flex;
  flex-direction: column;
  min-width: 160px;
  max-width: 260px;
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
