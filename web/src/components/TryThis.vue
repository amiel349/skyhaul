<script setup lang="ts">
// A short checklist for the owner of a running simulation, as a "Try this 1/4" pill in the header with a
// popover that lists the steps and the next hint. A step is ticked by what the stores
// observe (a command the drone accepted, an alert and its acknowledgement), never by a click here.
// Ticks and dismissal are kept in sessionStorage for one run (no credential); a new run starts over.
import { computed, nextTick, ref, useId, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { serverNow } from "../api/serverClock";
import { useSelectionStore } from "../stores/selection";
import { useAlertsStore } from "../stores/alerts";
import { useAuthStore } from "../stores/auth";
import { useCommandsStore } from "../stores/commands";
import { namespaceOf } from "../stores/namespace";
import { useSandboxStore } from "../stores/sandbox";
import AppButton from "./AppButton.vue";
import { usePopover } from "./usePopover";

const STORAGE_KEY = "skyhaul.try-this";

// There is no mission screen, so a patrol cannot be started here. Sending a drone home (which ends
// its patrol) takes that step's place, and comes first: a patrolling drone refuses GOTO.
const STEPS = [
  {
    id: "return_home",
    label: "Send a drone home",
    hint: "Select a drone, choose Return home and press Send Return home. This also ends its patrol.",
  },
  {
    id: "goto",
    label: "Send a drone to a destination",
    hint: "While it is still flying home, choose Go to and pick a point on the map. A patrolling drone may refuse Go to. A landed drone must arm and take off first.",
  },
  {
    id: "link",
    label: "Cut a drone's link",
    hint: "Select a drone and press Drop link for 30 s under Break something.",
  },
  {
    id: "ack",
    label: "Acknowledge the Link lost alert",
    hint: "Press Acknowledge while the alert is open, about 30 seconds. If you miss it, cut a link again.",
  },
] as const;
type StepId = (typeof STEPS)[number]["id"];

interface Progress {
  namespace: string;
  done: StepId[];
  dismissed: boolean;
  replayedAt?: number;
}

function load(namespace: string): Progress {
  const fresh: Progress = { namespace, done: [], dismissed: false };
  try {
    const stored = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? "null") as Partial<Progress> | null;
    const done = stored?.done;
    if (stored?.namespace !== namespace || !Array.isArray(done)) return fresh;
    return {
      namespace,
      done: STEPS.map((step) => step.id).filter((id) => done.includes(id)),
      dismissed: stored.dismissed === true,
      replayedAt: typeof stored.replayedAt === "number" && Number.isFinite(stored.replayedAt) ? stored.replayedAt : undefined,
    };
  } catch {
    return fresh; // no storage, or not what we wrote
  }
}

function save(progress: Progress): void {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(progress));
  } catch {
    // No storage: the ticks last as long as the page.
  }
}

const emit = defineEmits<{ replayAvailable: [available: boolean]; focusSimulation: [] }>();
const route = useRoute();
const router = useRouter();
const selection = useSelectionStore();
/** The steps (select a drone, pick a point, Break something) can only be done on the Map page, so the pill is only there. */
const onMap = computed(() => route.name === "fleet" || route.name === "drone");

const alerts = useAlertsStore();
const auth = useAuthStore();
const commands = useCommandsStore();
const sandbox = useSandboxStore();

const namespace = computed(() =>
  auth.can("sandbox:use") && sandbox.sandbox?.state === "RUNNING" ? sandbox.sandbox.namespace : null,
);

const progress = ref<Progress | null>(null);
watch(namespace, (ns) => { progress.value = ns ? load(ns) : null; }, { immediate: true });
const afterReplay = (iso: string | null): boolean =>
  progress.value?.replayedAt === undefined || (iso !== null && Date.parse(iso) >= progress.value.replayedAt);

/** What the stores show right now for this run. It can go away again (a cleared alert is dropped). */
const observed = computed<StepId[]>(() => {
  const ns = namespace.value;
  if (!ns) return [];
  const accepted = new Set<string>();
  for (const [droneId, rows] of commands.byDrone) {
    if (namespaceOf(droneId) !== ns) continue;
    for (const row of rows) if (row.status === "ACKED" && afterReplay(row.replied_at ?? row.created_at)) accepted.add(row.type);
  }
  const lost = [...alerts.byId.values()].filter(
    (alert) => alert.code === "LINK_LOST" && namespaceOf(alert.drone_id) === ns && afterReplay(alert.raised_at),
  );
  const seen: Record<StepId, boolean> = {
    return_home: accepted.has("RETURN_HOME"),
    goto: accepted.has("GOTO"),
    link: lost.length > 0,
    ack: lost.some((alert) => alert.acknowledged_by !== null && alert.acknowledged_by === auth.user?.id && afterReplay(alert.acknowledged_at)),
  };
  return STEPS.map((step) => step.id).filter((id) => seen[id]);
});

watch(observed, (seen) => {
  const current = progress.value;
  if (!current || current.namespace !== namespace.value) return;
  const added = seen.filter((id) => !current.done.includes(id));
  if (!added.length) return;
  progress.value = { ...current, done: [...current.done, ...added] };
  save(progress.value);
}, { immediate: true });

const isDone = (id: StepId): boolean => progress.value?.done.includes(id) ?? false;
const hint = computed(
  () => STEPS.find((step) => !isDone(step.id))?.hint ?? "All done. Keep exploring, or start a new simulation.",
);
const allDone = computed(() => progress.value?.done.length === STEPS.length);
const replayAvailable = computed(() => allDone.value || Boolean(progress.value?.dismissed));
watch(replayAvailable, (available) => emit("replayAvailable", available), { immediate: true });

const root = ref<HTMLElement | null>(null);
const pill = ref<InstanceType<typeof AppButton> | null>(null);
const closeButton = ref<InstanceType<typeof AppButton> | null>(null);
const popover = usePopover(root, () => {
  if (pill.value) pill.value.$el.focus();
  else emit("focusSimulation");
});
watch(allDone, async (done) => {
  if (!done || document.activeElement !== pill.value?.$el) return;
  await nextTick();
  if (closeButton.value) closeButton.value.$el.focus();
  else emit("focusSimulation");
});
const panelId = useId();

async function replay(): Promise<void> {
  const ns = namespace.value;
  if (!ns || !replayAvailable.value) return;
  if (!onMap.value) {
    await router.push(selection.selectedId ? { name: "drone", params: { id: selection.selectedId } } : { name: "fleet" });
  }
  if (!onMap.value || namespace.value !== ns) return;
  progress.value = { namespace: ns, done: [], dismissed: false, replayedAt: serverNow() };
  save(progress.value);
  popover.open.value = true;
  await nextTick();
  pill.value?.$el.focus();
}

defineExpose({ replay });

function dismiss(): void {
  if (!progress.value) return;
  popover.close(true);
  progress.value = { ...progress.value, dismissed: true };
  save(progress.value);
}
</script>

<template>
  <div
    v-if="onMap && progress && !progress.dismissed && (!allDone || popover.open.value)"
    ref="root"
    class="try"
    data-testid="try-this"
    v-on="popover.handlers"
  >
    <AppButton
      v-if="!allDone"
      ref="pill"
      size="sm"
      :aria-expanded="popover.open.value"
      :aria-controls="popover.open.value ? panelId : undefined"
      data-testid="try-this-pill"
      @click="popover.toggle()"
    >
      <span class="label-text">Try this</span>
      <span
        class="count"
        data-testid="try-this-count"
      >{{ progress.done.length }}/{{ STEPS.length }}</span>
    </AppButton>
    <section
      v-if="popover.open.value"
      :id="panelId"
      class="panel"
      aria-labelledby="try-heading"
      data-testid="try-this-panel"
    >
      <h2 id="try-heading">
        Try this
      </h2>
      <ul aria-labelledby="try-heading">
        <li
          v-for="step in STEPS"
          :key="step.id"
          :class="{ done: isDone(step.id) }"
          :data-done="isDone(step.id)"
          :data-testid="`try-this-${step.id}`"
        >
          <span
            class="box"
            aria-hidden="true"
          />
          <span class="label">{{ step.label }}</span>
          <span class="sr">{{ isDone(step.id) ? "(done)" : "(to do)" }}</span>
        </li>
      </ul>
      <p
        class="hint"
        data-testid="try-this-hint"
      >
        {{ allDone ? "" : "Next: " }}{{ hint }}
      </p>
      <AppButton
        ref="closeButton"
        size="sm"
        variant="ghost"
        class="dismiss"
        :aria-label="allDone ? 'Close the completed checklist' : 'Dismiss the checklist'"
        data-testid="try-this-dismiss"
        @click="dismiss"
      >
        {{ allDone ? "Close" : "Dismiss" }}
      </AppButton>
    </section>
  </div>
</template>

<style scoped>
.try {
  position: relative;
}
@media (max-width: 699px) {
  .label-text {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
}
.count {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}
.panel {
  position: absolute;
  right: 0;
  top: calc(100% + var(--space-2));
  z-index: 2000;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  width: 320px;
  max-width: 90vw;
  padding: var(--space-3);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
h2 {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
}
.hint {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--muted);
}
.dismiss {
  align-self: flex-end;
}
ul {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  list-style: none;
  margin: 0;
  padding: 0;
  font-size: var(--text-sm);
}
li {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}
.box {
  position: relative;
  flex: none;
  width: 12px;
  height: 12px;
  border: 1px solid var(--muted);
  border-radius: var(--radius-sm);
}
.done .box {
  border-color: var(--ok);
}
.done .box::after {
  content: "";
  position: absolute;
  left: 3px;
  top: 0;
  width: 3px;
  height: 7px;
  border: solid var(--ok);
  border-width: 0 2px 2px 0;
  transform: rotate(45deg);
}
.done .label {
  color: var(--muted);
  text-decoration: line-through;
}
.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
