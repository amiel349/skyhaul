<script setup lang="ts">
// The first-action card at the foot of the map (issue 431): the first order, its result, then "Or just ask".
// One card at a time; what it shows is the firstAction store's. It is part of the page, not a dialog: it never
// takes the focus when it appears, and the map, the list and the panel stay usable around it. After the visitor's
// own press it keeps their place: the new heading when the pressed button goes away, the map after Close (the
// page does that), the pick bar's Cancel after Go to (the map pick does that).
import { computed, nextTick, useTemplateRef, watch } from "vue";
import { blockedReason } from "../commands/availability";
import { COMMAND_STATUS_LABEL, commandLabel, commandOutcome } from "../commands/outcome";
import { STATUS_TONE } from "../logs/view";
import { useConnectionStore } from "../stores/connection";
import { useFirstActionStore } from "../stores/firstAction";
import { useFleetStore } from "../stores/fleet";
import { useSelectionStore } from "../stores/selection";
import SUGGESTIONS from "../chat/suggestions.json";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import IconButton from "./IconButton.vue";
import StatusChip from "./StatusChip.vue";

const emit = defineEmits<{ closed: [] }>();
const first = useFirstActionStore();
const fleet = useFleetStore();
const selection = useSelectionStore();
const connection = useConnectionStore();

const selected = computed(() => (selection.selectedId ? fleet.drones.get(selection.selectedId) ?? null : null));
const latest = computed(() => first.latest);
const latestDrone = computed(() => (latest.value ? fleet.drones.get(latest.value.drone_id)?.name ?? latest.value.drone_id : ""));
const failed = computed(() => latest.value !== null && ["NACKED", "TIMED_OUT", "FAILED"].includes(latest.value.status));
/** The order is offered first, and again after a command that did not go through. */
const offersOrder = computed(() => first.visible === "order" || (first.visible === "result" && failed.value));

const homeReason = computed(() => {
  const drone = selected.value;
  if (!drone) return "Select a drone on the map or in the list";
  const live = connection.status === "live" && drone.state?.link !== "LOST";
  return blockedReason("RETURN_HOME", drone.state ?? null, live);
});
const onPatrol = computed(() => Boolean(selected.value?.state?.mission_id));

/** The result, said once: the status region keeps its place while the text changes. */
const announced = computed(() => {
  if (first.visible === "order") return first.sendError ?? "";
  const row = latest.value;
  if (first.visible !== "result" || !row) return "";
  const outcome = commandOutcome(row, commandLabel(row.type));
  if (row.status === "ACKED") return `${latestDrone.value} accepted ${commandLabel(row.type)}.`;
  const said = outcome.text.endsWith(".") ? outcome.text : `${outcome.text}.`;
  return failed.value ? `${said} Pick another drone on the map, or try again.` : outcome.text;
});

const next = computed(() =>
  latest.value?.type === "RETURN_HOME"
    ? "Next: while it flies home, send it somewhere else. Or ask SkyhaulAI to do it for you."
    : "Next: send it somewhere else. Or ask SkyhaulAI to do it for you.",
);

function goTo(): void {
  const id = selection.selectedId ?? latest.value?.drone_id ?? null;
  if (id === null) return;
  if (selection.selectedId !== id) selection.select(id);
  selection.inspector = "drone"; // the Drone tab's command form takes the request
  selection.goToRequest = id;
}

function close(): void {
  emit("closed");
  first.end();
}

// Which buttons the card shows. When they change under a focused button, the focus would fall to the page.
const root = useTemplateRef<HTMLElement>("root");
const heading = useTemplateRef<HTMLElement>("heading");
const shown = computed(() => `${first.visible}:${offersOrder.value}`);
let pressed = false;
let held: Element | null = null;
watch(shown, () => {
  held = root.value?.contains(document.activeElement) ? document.activeElement : null;
}, { flush: "pre" });
watch(shown, () => {
  // After the visitor's press, or when the focused button went away; a result that arrives while the focus
  // is elsewhere moves nothing.
  if (pressed || (held !== null && !held.isConnected)) heading.value?.focus();
  pressed = false;
  held = null;
}, { flush: "post" });

async function sendHome(droneId: string): Promise<void> {
  pressed = true;
  await first.sendHome(droneId);
  await nextTick();
  pressed = false; // not sent: the button stays, and so does the focus
}
</script>

<template>
  <section
    v-if="first.visible"
    ref="root"
    class="card"
    :class="{ done: first.visible === 'result' && latest?.status === 'ACKED' }"
    :aria-labelledby="`first-action-${first.visible}`"
    data-testid="first-action"
    :data-stage="first.visible"
  >
    <div class="head">
      <h2
        v-if="first.visible === 'order'"
        id="first-action-order"
        ref="heading"
        tabindex="-1"
      >
        Your drones are flying. Give your first order.
      </h2>
      <h2
        v-else-if="first.visible === 'result' && latest"
        id="first-action-result"
        ref="heading"
        tabindex="-1"
        class="result"
      >
        <span>{{ latestDrone }}: {{ commandLabel(latest.type) }}</span>
        <StatusChip
          :state="latest.status"
          :text="COMMAND_STATUS_LABEL[latest.status]"
          :tone="STATUS_TONE[latest.status]"
          testid="first-action-status"
        />
      </h2>
      <h2
        v-else-if="first.visible === 'chat'"
        id="first-action-chat"
        ref="heading"
        tabindex="-1"
      >
        Or just ask.
      </h2>
      <IconButton
        icon="close"
        :label="first.visible === 'order' ? 'Not now' : 'Close'"
        data-testid="first-action-close"
        @click="close"
      />
    </div>

    <p
      v-if="first.visible === 'order' && selected"
      class="more"
    >
      {{ selected.name }} is selected.{{ onPatrol ? " Return home ends its patrol." : "" }} Pick another drone on the map to send that one.
    </p>
    <p
      v-if="first.visible === 'chat'"
    >
      SkyhaulAI can plan and fly for you, and asks before anything moves.
    </p>
    <!-- The outcome of the visitor's command, announced once as it changes. Seen only when it says why
         something did not go through: an accepted or pending command is already in the title's chip. -->
    <p
      role="status"
      class="announce"
      :class="{ failed: failed || Boolean(first.sendError), 'sr-only': !failed && !first.sendError }"
      data-testid="first-action-outcome"
    >
      {{ announced }}
    </p>
    <p
      v-if="first.visible === 'result' && latest?.status === 'ACKED'"
      class="more"
    >
      {{ next }}
    </p>

    <div class="actions">
      <template v-if="offersOrder">
        <AppButton
          variant="primary"
          :disabled="Boolean(homeReason)"
          :reason="homeReason ?? undefined"
          data-testid="first-action-send-home"
          @click="selected && void sendHome(selected.id)"
        >
          <template #icon>
            <AppIcon name="home" />
          </template>
          Send {{ selected?.name ?? "a drone" }} home
        </AppButton>
        <AppButton
          :disabled="!selected"
          reason="Select a drone on the map or in the list"
          data-testid="first-action-go-to"
          @click="goTo"
        >
          <template #icon>
            <AppIcon name="target" />
          </template>
          Go to… a point on the map
        </AppButton>
      </template>
      <template v-else-if="first.visible === 'result' && latest?.status === 'ACKED'">
        <AppButton
          variant="primary"
          data-testid="first-action-go-to"
          @click="goTo"
        >
          <template #icon>
            <AppIcon name="target" />
          </template>
          Go to… a point on the map
        </AppButton>
        <AppButton
          data-testid="first-action-ask"
          @click="first.askSkyhaulAI()"
        >
          <template #icon>
            <AppIcon name="spark" />
          </template>
          Ask SkyhaulAI
        </AppButton>
      </template>
      <template v-else-if="first.visible === 'chat'">
        <AppButton
          v-for="example in SUGGESTIONS.simple"
          :key="example"
          data-testid="first-action-example"
          @click="first.askSkyhaulAI(example)"
        >
          <template #icon>
            <AppIcon name="spark" />
          </template>
          {{ example }}
        </AppButton>
      </template>
    </div>
  </section>
</template>

<style scoped>
/* No animation at all: it appears in place, so nothing moves under prefers-reduced-motion either. */
.card {
  display: grid;
  gap: var(--space-2);
  width: min(560px, 100%);
  padding: var(--space-3) var(--space-4);
  background: var(--panel);
  border: 1px solid var(--line);
  border-left: 3px solid var(--accent);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
.card.done {
  border-left-color: var(--ok);
}
.head {
  display: flex;
  align-items: flex-start;
  gap: var(--space-2);
}
h2 {
  flex: 1;
  outline-offset: 2px;
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
}
h2.result {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
}
p {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--muted);
}
.announce {
  color: var(--ink);
}
.announce.failed {
  color: var(--crit);
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}
/* A phone: title and buttons only, full width, 44 px targets, so the selected drone stays in view above. */
@media (max-width: 1000px) {
  .card {
    padding: var(--space-3);
  }
  h2 {
    font-size: var(--text-md);
  }
  .more {
    display: none;
  }
  .actions {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
  }
  .actions > :deep(*),
  .head > :deep(button) {
    min-height: 44px;
  }
  .head > :deep(button) {
    min-width: 44px;
  }
}
</style>
