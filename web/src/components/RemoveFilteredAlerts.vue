<script setup lang="ts">
// "Remove N filtered alerts" in a ⋯ menu next to the Alerts page filters, only while something matches, and
// its confirmation (ADR 0020): count with a dry run, confirm that count, and ask again if the server's matches
// changed in between.
import { computed, reactive, shallowRef } from "vue";
import type { AlertFilter, AlertRemovePreview } from "../api/types";
import { matchesFilter, useAlertsStore } from "../stores/alerts";
import { useFleetStore } from "../stores/fleet";
import ConfirmDialog from "./ConfirmDialog.vue";
import RowMenu from "./RowMenu.vue";

const emit = defineEmits<{ removed: [] }>();
const alerts = useAlertsStore();
const fleet = useFleetStore();

/** The table holds only what it loaded, so this can be less than what the server matches. */
const shown = computed(() => alerts.visible.length);
const plural = (count: number): string => (count === 1 ? "alert" : "alerts");

interface Question {
  /** Frozen when the dialog opens: what is counted is what gets removed, whatever the table does next. */
  readonly filter: AlertFilter;
  readonly words: string;
  /** Null while the dry run is on its way. */
  preview: AlertRemovePreview | null;
  unacknowledged: string;
  changed: boolean;
  busy: boolean;
}
const question = shallowRef<Question | null>(null);
const error = shallowRef("");
const notice = shallowRef("");

function describe(filter: AlertFilter): string {
  const parts: string[] = [];
  if (filter.severity) parts.push(`severity ${filter.severity.toLowerCase()}`);
  if (filter.drone_id) parts.push(`drone ${fleet.drones.get(filter.drone_id)?.name ?? filter.drone_id}`);
  if (parts.length === 0 && !filter.open) return "none (every alert, open and cleared)";
  parts.push(filter.open ? "open only" : "open and cleared");
  return parts.join(", ");
}

/** The dry run has no unacknowledged count, so it comes from the table and is exact only if the table has them all. */
function describeUnacknowledged(filter: AlertFilter, preview: AlertRemovePreview): string {
  const held = [...alerts.byId.values()].filter((alert) => matchesFilter(alert, filter));
  const count = held.filter((alert) => !alert.acknowledged_at).length;
  const verb = count === 1 ? "is" : "are";
  if (!preview.capped && held.length === preview.matched) return `${count} of them ${verb} not acknowledged yet.`;
  return (
    "The table does not hold exactly these alerts, so how many of them are not acknowledged yet is not known. " +
    `In the table, ${count} of ${held.length} matching ${plural(held.length)} ${verb} not acknowledged yet.`
  );
}

function fail(asked: Question, message: string): void {
  if (question.value === asked) question.value = null;
  error.value = message;
}

async function countMatches(asked: Question): Promise<void> {
  const result = await alerts.dryRun(asked.filter);
  if (question.value !== asked) return; // cancelled while counting
  if (!result.ok) {
    fail(asked, result.message);
    return;
  }
  asked.unacknowledged = describeUnacknowledged(asked.filter, result);
  asked.preview = { matched: result.matched, capped: result.capped };
}

function ask(): void {
  const filter = { ...alerts.activeFilter };
  error.value = "";
  notice.value = "";
  const asked = reactive<Question>({
    filter,
    words: describe(filter),
    preview: null,
    unacknowledged: "",
    changed: false,
    busy: false,
  });
  question.value = asked;
  void countMatches(asked);
}

async function confirm(): Promise<void> {
  const asked = question.value;
  if (!asked?.preview || asked.busy) return;
  asked.busy = true;
  const result = await alerts.removeMatching(asked.filter, asked.preview.matched);
  asked.busy = false;
  if (result.ok) {
    if (question.value === asked) question.value = null;
    if (result.capped) {
      notice.value = `Removed ${result.removed} ${plural(result.removed)}. More alerts match: remove again for the next ones.`;
    }
    emit("removed");
  } else if (result.changed && question.value === asked) {
    // Never confirm a different set silently: count again and let the user decide.
    asked.changed = true;
    asked.preview = null;
    await countMatches(asked);
  } else {
    fail(asked, result.message);
  }
}
</script>

<template>
  <div class="bulk">
    <!-- Nothing to remove, nothing to offer. -->
    <RowMenu
      v-if="shown > 0"
      class="trigger"
      label="Actions for the filtered alerts"
      :items="[{ key: 'remove', label: `Remove ${shown} filtered ${plural(shown)}`, tone: 'danger' }]"
      testid="alerts-remove-filtered"
      @select="ask"
    />
    <p
      v-if="error"
      class="line err"
      role="alert"
      data-testid="alerts-remove-error"
    >
      {{ error }}
    </p>
    <p
      v-if="notice"
      class="line"
      role="status"
      data-testid="alerts-remove-notice"
    >
      {{ notice }}
    </p>
    <ConfirmDialog
      :open="question !== null"
      title="Remove filtered alerts?"
      confirm-label="Remove"
      :confirm-disabled="!question?.preview?.matched"
      :busy="question?.busy ?? false"
      testid="alerts-remove-dialog"
      @confirm="void confirm()"
      @cancel="question = null"
    >
      <template v-if="question">
        <p
          v-if="question.changed"
          class="err"
          role="alert"
        >
          The matching alerts changed, so nothing was removed. Check the new count and confirm again.
        </p>
        <p
          v-if="!question.preview"
          role="status"
        >
          Counting the matching alerts...
        </p>
        <p v-else-if="question.preview.matched === 0">
          No alerts match these filters any more.
        </p>
        <template v-else>
          <p>
            This removes <strong>{{ question.preview.matched }}</strong> {{ plural(question.preview.matched) }} for
            everyone. It cannot be undone.
          </p>
          <p v-if="question.preview.capped">
            More than {{ question.preview.matched }} alerts match. Only the newest {{ question.preview.matched }} are
            removed now; the rest remain.
          </p>
          <p>{{ question.unacknowledged }}</p>
        </template>
        <p>Filters: {{ question.words }}.</p>
      </template>
    </ConfirmDialog>
  </div>
</template>

<style scoped>
.bulk {
  display: contents;
}
/* A flex child of the filter row (through .bulk): sits level with the selects, which have their label above. */
.trigger {
  align-self: flex-end;
}
.line {
  flex-basis: 100%;
  margin: 0;
}
.err {
  color: var(--crit);
}
</style>
