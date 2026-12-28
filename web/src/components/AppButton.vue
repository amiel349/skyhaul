<script setup lang="ts">
import { computed, ref, useAttrs } from "vue";
import type { RouteLocationRaw } from "vue-router";
import { useTooltip } from "./useTooltip";

// A feature draws its buttons with this and nothing else (skill ui-design). Variants: primary (one per
// area, the next action), secondary (outline), ghost (text only) and danger (red text). `solid` fills a
// danger button; only the final confirm in a dialog uses it. With `to` it is a link that looks like a
// button (a RouterLink: open in a new tab works); a link is never disabled or loading.
defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    variant?: "primary" | "secondary" | "ghost" | "danger";
    /** Filled critical colour. Only with `danger`, and only on a dialog's confirm button. */
    solid?: boolean;
    size?: "sm" | "md";
    loading?: boolean;
    type?: "button" | "submit" | "reset";
    disabled?: boolean;
    /**
     * Why the button cannot be used right now. With `disabled`, the button keeps keyboard focus and
     * says why in a tooltip (`aria-disabled`, click ignored) instead of a native `disabled`, which
     * would take it out of the tab order.
     */
    reason?: string;
    /** Where the button goes: it is drawn as a link to this route. */
    to?: RouteLocationRaw;
  }>(),
  { variant: "secondary", solid: false, size: "md", loading: false, type: "button", disabled: false, reason: undefined, to: undefined },
);
const emit = defineEmits<{ click: [event: MouseEvent] }>();

// A loading button is a disabled button that keeps its text: the browser then fires no click at all.
const explained = computed(() => props.disabled && Boolean(props.reason));
const nativeDisabled = computed(() => props.loading || (props.disabled && !explained.value));

const el = ref<HTMLElement | null>(null);
const tip = useTooltip(el, () => explained.value);

// The caller's own attributes (data-testid, aria-describedby, ...) stay; the explained and busy states add to them.
const attrs = useAttrs();
const buttonAttrs = computed(() => ({
  ...attrs,
  ...(props.loading ? { "aria-busy": "true" as const } : {}),
  ...(explained.value
    ? {
        "aria-disabled": "true" as const,
        "aria-describedby": [attrs["aria-describedby"], tip.id].filter(Boolean).join(" "),
      }
    : {}),
}));

function onClick(event: MouseEvent): void {
  if (explained.value) {
    event.preventDefault();
    return;
  }
  emit("click", event);
}
</script>

<template>
  <RouterLink
    v-if="to"
    v-bind="attrs"
    :to="to"
    class="btn"
    :class="[`v-${variant}`, `s-${size}`]"
  >
    <span class="content">
      <span
        v-if="$slots.icon"
        class="icon"
        aria-hidden="true"
      ><slot name="icon" /></span>
      <slot />
    </span>
  </RouterLink>
  <button
    v-else
    v-bind="buttonAttrs"
    ref="el"
    :type="type"
    class="btn"
    :class="[`v-${variant}`, `s-${size}`, { loading, solid: solid && variant === 'danger' }]"
    :disabled="nativeDisabled"
    v-on="tip.handlers"
    @click="onClick"
  >
    <!-- Only the content dims when disabled, so the reason bubble below keeps full contrast. -->
    <span class="content">
      <span
        v-if="loading"
        class="spin"
        aria-hidden="true"
      />
      <span
        v-if="$slots.icon"
        class="icon"
        aria-hidden="true"
      ><slot name="icon" /></span>
      <slot />
    </span>
    <!-- Inside the button but hidden from the name (aria-hidden); it still describes it (aria-describedby). -->
    <span
      v-if="explained"
      :id="tip.id"
      :ref="tip.bubble"
      popover="manual"
      class="tip"
      aria-hidden="true"
    >{{ reason }}</span>
  </button>
</template>

<style scoped>
.btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--space-2);
  font: inherit;
  font-size: var(--text-sm);
  font-weight: 600;
  line-height: 1.2;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  cursor: pointer;
  white-space: nowrap;
  text-decoration: none;
}
.s-md {
  height: 32px;
  padding: 0 var(--space-3);
}
.s-sm {
  height: 28px;
  padding: 0 var(--space-2);
}
/* A finger needs 44 px: the hit area grows past the box, the layout does not change. */
@media (pointer: coarse) {
  .btn::after {
    content: "";
    position: absolute;
    top: min(0px, calc((100% - 44px) / 2));
    bottom: min(0px, calc((100% - 44px) / 2));
    left: min(0px, calc((100% - 44px) / 2));
    right: min(0px, calc((100% - 44px) / 2));
  }
}
.content {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--space-2);
}
.icon {
  display: inline-flex;
}
.v-primary {
  background: var(--accent);
  color: var(--on-accent);
  border-color: var(--accent);
}
.v-secondary {
  background: transparent;
  color: var(--ink);
  border-color: var(--control-line);
}
.v-ghost {
  background: transparent;
  color: var(--accent);
}
.v-danger {
  background: transparent;
  color: var(--crit);
}
.v-primary:hover:not(:disabled):not([aria-disabled="true"]) {
  filter: brightness(1.12);
}
.v-secondary:hover:not(:disabled):not([aria-disabled="true"]),
.v-ghost:hover:not(:disabled):not([aria-disabled="true"]) {
  background: var(--hover);
}
.v-danger:hover:not(:disabled):not([aria-disabled="true"]) {
  background: var(--tint-crit);
}
.v-danger.solid {
  background: var(--crit);
  color: var(--on-accent);
  border-color: var(--crit);
}
.v-danger.solid:hover:not(:disabled):not([aria-disabled="true"]) {
  background: var(--crit);
  filter: brightness(1.12);
}
/* A faded critical fill drops the label under 2:1 in both themes. The disabled confirm keeps the
   full fill and an opaque label, which stays at the enabled contrast (about 5.7:1 light, 6.2:1 dark). */
.v-danger.solid:disabled,
.v-danger.solid[aria-disabled="true"] {
  background: var(--crit);
  border-color: var(--crit);
  color: var(--on-accent);
}
.v-danger.solid:disabled .content,
.v-danger.solid[aria-disabled="true"] .content {
  opacity: 1;
}
.btn:focus-visible {
  outline: 2px solid var(--focus);
  outline-offset: 2px;
}
/* Dim the face, not the element: opacity on the button would dim the reason bubble and trap it in a stacking context. */
.btn:disabled,
.btn[aria-disabled="true"] {
  cursor: not-allowed;
}
.btn:disabled .content,
.btn[aria-disabled="true"] .content {
  opacity: 0.55;
}
.v-primary:disabled,
.v-primary[aria-disabled="true"] {
  background: color-mix(in srgb, var(--accent) 55%, transparent);
  border-color: transparent;
}
.v-secondary:disabled,
.v-secondary[aria-disabled="true"] {
  border-color: color-mix(in srgb, var(--control-line) 55%, transparent);
}
.btn.loading {
  cursor: progress;
}
.spin {
  width: 10px;
  height: 10px;
  border: 2px solid currentColor;
  border-right-color: transparent;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .spin {
    animation: none;
  }
}
</style>
