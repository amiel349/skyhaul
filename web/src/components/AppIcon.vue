<script setup lang="ts">
import { computed } from "vue";

// The one icon set (ADR 0017): hand-written strokes on a 24 px grid, drawn in currentColor.
// `fill` paths are solid dots. Add an icon here, not as a new package or an inline SVG in a feature.
interface Shape {
  d: string;
  fill?: boolean;
}
const dot = (x: number, y: number): Shape => ({ d: `M${x - 1.5} ${y}a1.5 1.5 0 1 0 3 0a1.5 1.5 0 1 0-3 0`, fill: true });

const ICONS = {
  // A four-point spark with a small companion: the Ask SkyhaulAI mark.
  spark: [{ d: "M11 4c.6 4.6 2.6 7.4 8 8-5.4.6-7.4 3.4-8 8-.6-4.6-2.6-7.4-8-8 5.4-.6 7.4-3.4 8-8z" }, { d: "M19 3v4M17 5h4" }],
  menu: [{ d: "M4 7h16M4 12h16M4 17h16" }],
  close: [{ d: "M6 6l12 12M18 6L6 18" }],
  more: [dot(5, 12), dot(12, 12), dot(19, 12)],
  info: [{ d: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z" }, { d: "M12 11v5" }, { d: "M12 7.5h.01" }],
  chevron: [{ d: "M6 9l6 6 6-6" }],
  send: [{ d: "M21 3L3 10.5l7 2.5 2.5 7L21 3z" }, { d: "M10 13l4-4" }],
  pin: [{ d: "M12 21s-6-5.6-6-10.5a6 6 0 1 1 12 0C18 15.4 12 21 12 21z" }, { d: "M12 12.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4z" }],
  refresh: [{ d: "M20 12a8 8 0 1 1-2.6-5.9" }, { d: "M20 4v5h-5" }],
  plus: [{ d: "M12 5v14M5 12h14" }],
  minus: [{ d: "M5 12h14" }],
  check: [{ d: "M5 12.5l4.5 4.5L19 7.5" }],
  alert: [{ d: "M12 4l9 16H3z" }, { d: "M12 10v4" }, { d: "M12 17h.01" }],
  layers: [{ d: "M12 3l9 5-9 5-9-5 9-5z" }, { d: "M3 13l9 5 9-5" }],
  // A pencil (rename) and a back arrow (leave a page for its list).
  edit: [{ d: "M4 20h4L19 9l-4-4L4 16v4z" }, { d: "M13 7l4 4" }],
  "arrow-left": [{ d: "M19 12H5" }, { d: "M11 6l-6 6 6 6" }],
  crosshair: [{ d: "M12 19a7 7 0 1 0 0-14 7 7 0 0 0 0 14z" }, { d: "M12 2v4M12 18v4M2 12h4M18 12h4" }],
  bell: [{ d: "M18 8a6 6 0 0 0-12 0c0 5-2 7-2 7h16s-2-2-2-7zM10 19h4" }],
  home: [{ d: "m3 11 9-8 9 8M6 10v10h12V10M10 20v-6h4v6" }],
  target: [
    { d: "M12 19a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM12 2v4M12 18v4M2 12h4M18 12h4" },
    dot(12, 12),
  ],
  // A speech bubble: Send feedback, and the admin's Feedback page.
  message: [{ d: "M4 5h16v11H9l-5 4V5z" }, { d: "M8 9h8M8 12h5" }],
} satisfies Record<string, Shape[]>;

export type IconName = keyof typeof ICONS;

const props = withDefaults(
  defineProps<{
    name: IconName;
    size?: 16 | 20;
    /** Gives the icon a name for screen readers. Without it the icon is decoration and is hidden from them. */
    label?: string;
  }>(),
  { size: 16, label: undefined },
);

const shapes = computed<Shape[]>(() => ICONS[props.name]);
</script>

<template>
  <svg
    class="icon"
    viewBox="0 0 24 24"
    :width="size"
    :height="size"
    fill="none"
    stroke="currentColor"
    stroke-width="1.75"
    stroke-linecap="round"
    stroke-linejoin="round"
    :role="label ? 'img' : undefined"
    :aria-label="label"
    :aria-hidden="label ? undefined : 'true'"
    focusable="false"
    :data-icon="name"
  >
    <path
      v-for="(shape, index) in shapes"
      :key="index"
      :d="shape.d"
      :fill="shape.fill ? 'currentColor' : 'none'"
      :stroke-width="shape.fill ? 0 : undefined"
    />
  </svg>
</template>

<style scoped>
.icon {
  flex: none;
  display: inline-block;
  vertical-align: middle;
}
</style>
