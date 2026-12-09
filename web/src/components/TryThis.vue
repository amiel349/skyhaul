<script setup lang="ts">
// A short checklist for the owner of a running simulation. A step is ticked by what the stores
// observe (a command the drone accepted, an alert and its acknowledgement), never by a click here.
// Ticks and dismissal are kept in sessionStorage for one run (no credential); a new run starts over.
import { computed, ref, watch } from "vue";
import { useAlertsStore } from "../stores/alerts";
import { useAuthStore } from "../stores/auth";
import { useCommandsStore } from "../stores/commands";
import { namespaceOf } from "../stores/namespace";
import { useSandboxStore } from "../stores/sandbox";
import AppButton from "./AppButton.vue";

const STORAGE_KEY = "skyhaul.try-this";

// There is no mission screen, so a patrol cannot be started here. Sending a drone home (which ends
// its patrol) takes that step's place, and comes first: a patrolling drone refuses GOTO.
const STEPS = [
  {
    id: "return_home",
    label: "Send a drone home",
    hint: "Select a drone, choose RETURN_HOME and press Send. This also ends its patrol.",
  },
  {
    id: "goto",
    label: "Send a drone somewhere with GOTO",
    hint: "While it is still flying home, choose GOTO and pick a point on the map. A patrolling drone refuses GOTO; a landed one needs ARM and TAKEOFF first.",
  },
  {
    id: "link",
    label: "Cut a drone's link",
    hint: "Select a drone and press Drop link for 30 s under Break something.",
  },
  {
    id: "ack",
    label: "Acknowledge the LINK_LOST alert",
    hint: "Press Acknowledge while the alert is open, about 30 seconds. If you miss it, cut a link again.",
  },
] as const;
type StepId = (typeof STEPS)[number]["id"];

interface Progress {
  namespace: string;
  done: StepId[];
  dismissed: boolean;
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

const alerts = useAlertsStore();
const auth = useAuthStore();
const commands = useCommandsStore();
const sandbox = useSandboxStore();

const namespace = computed(() =>
  auth.can("sandbox:use") && sandbox.sandbox?.state === "RUNNING" ? sandbox.sandbox.namespace : null,
);

/** What the stores show right now for this run. It can go away again (a cleared alert is dropped). */
const observed = computed<StepId[]>(() => {
  const ns = namespace.value;
  if (!ns) return [];
  const accepted = new Set<string>();
  for (const [droneId, rows] of commands.byDrone) {
    if (namespaceOf(droneId) !== ns) continue;
    for (const row of rows) if (row.status === "ACKED") accepted.add(row.type);
  }
  const lost = [...alerts.byId.values()].filter(
    (alert) => alert.code === "LINK_LOST" && namespaceOf(alert.drone_id) === ns,
  );
  const seen: Record<StepId, boolean> = {
    return_home: accepted.has("RETURN_HOME"),
    goto: accepted.has("GOTO"),
    link: lost.length > 0,
    ack: lost.some((alert) => alert.acknowledged_by !== null && alert.acknowledged_by === auth.user?.id),
  };
  return STEPS.map((step) => step.id).filter((id) => seen[id]);
});

const progress = ref<Progress | null>(null);
watch(
  [namespace, observed],
  ([ns, seen]) => {
    if (!ns) {
      progress.value = null;
      return;
    }
    const current = progress.value?.namespace === ns ? progress.value : load(ns);
    const added = seen.filter((id) => !current.done.includes(id));
    progress.value = added.length > 0 ? { ...current, done: [...current.done, ...added] } : current;
    if (added.length > 0) save(progress.value);
  },
  { immediate: true },
);

const isDone = (id: StepId): boolean => progress.value?.done.includes(id) ?? false;
const hint = computed(
  () => STEPS.find((step) => !isDone(step.id))?.hint ?? "All done. Keep exploring, or start a new simulation.",
);
const allDone = computed(() => progress.value?.done.length === STEPS.length);

function dismiss(): void {
  if (!progress.value) return;
  progress.value = { ...progress.value, dismissed: true };
  save(progress.value);
}
</script>

<template>
  <section
    v-if="progress && !progress.dismissed"
    class="try"
    aria-labelledby="try-heading"
    data-testid="try-this"
  >
    <div class="head">
      <h2 id="try-heading">
        Try this
      </h2>
      <span
        class="count"
        role="status"
        data-testid="try-this-count"
      >{{ progress.done.length }} of {{ STEPS.length }} done</span>
    </div>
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
    <AppButton
      size="sm"
      variant="ghost"
      class="dismiss"
      aria-label="Dismiss the checklist"
      data-testid="try-this-dismiss"
      @click="dismiss"
    >
      Dismiss
    </AppButton>
    <p
      class="hint"
      data-testid="try-this-hint"
    >
      {{ allDone ? "" : "Next: " }}{{ hint }}
    </p>
  </section>
</template>

<style scoped>
.try {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 20px;
  padding: 6px 14px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
.head {
  display: flex;
  align-items: center;
  gap: 12px;
}
h2 {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
}
.count,
.hint {
  font-size: var(--text-xs);
  color: var(--muted);
}
.dismiss {
  margin-left: auto;
}
ul {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 20px;
  list-style: none;
  margin: 0;
  padding: 0;
  font-size: var(--text-sm);
}
li {
  display: flex;
  align-items: center;
  gap: 6px;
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
.hint {
  /* A line of its own under the steps. */
  flex-basis: 100%;
  margin: 0;
}
</style>
