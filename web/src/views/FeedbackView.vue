<script setup lang="ts">
// The Feedback page (admin only, issue 230): what users sent, newest first, read from the server with a
// cursor. A message is interpolated text, never HTML: anyone signed in can write it. Delete is in the row's
// ⋯ menu and asks first. The router and the nav gate the page by role; the server refuses everyone else.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import AppButton from "../components/AppButton.vue";
import ConfirmDialog from "../components/ConfirmDialog.vue";
import EmptyState from "../components/EmptyState.vue";
import RelTime from "../components/RelTime.vue";
import RowMenu from "../components/RowMenu.vue";
import { useAuthStore } from "../stores/auth";
import { useFleetStore } from "../stores/fleet";
import { useFeedbackStore, type Feedback } from "../stores/feedback";

const feedback = useFeedbackStore();
const fleet = useFleetStore();
const auth = useAuthStore();
const pending = ref<Feedback | null>(null);
const deleting = ref(false);
const deleteError = ref<string | null>(null);

onMounted(() => {
  void feedback.load();
  void fleet.loadAll();
  fleet.startRealtime();
});
onBeforeUnmount(() => {
  if (auth.token) fleet.stopRealtime();
});

const MODES: Record<string, string> = { simple: "Simple mode", gemini: "Smart mode" };

function contextText(item: Feedback): string {
  const c = item.context;
  return [
    item.role,
    c.route ? `on ${c.route}` : null,
    c.copilot_mode ? MODES[c.copilot_mode] : null,
    c.sandbox_state ? `simulation ${c.sandbox_state.toLowerCase()}` : null,
    c.app_version ? `v${c.app_version}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

const empty = computed(() => feedback.loaded && feedback.items.length === 0 && !feedback.loadError);

function askDelete(item: Feedback): void {
  deleteError.value = null;
  pending.value = item;
}

async function confirmDelete(): Promise<void> {
  if (!pending.value) return;
  deleting.value = true;
  const result = await feedback.remove(pending.value.id);
  deleting.value = false;
  if (result.ok) pending.value = null;
  else deleteError.value = result.message;
}
</script>

<template>
  <div class="page">
    <main
      class="main"
      aria-labelledby="feedback-page-heading"
    >
      <div class="bar">
        <h1 id="feedback-page-heading">
          Feedback
        </h1>
        <AppButton
          size="sm"
          variant="secondary"
          :loading="feedback.loading && !feedback.cursor"
          data-testid="feedback-refresh"
          @click="void feedback.load()"
        >
          Refresh
        </AppButton>
      </div>
      <p
        v-if="feedback.loadError"
        class="err"
        role="alert"
      >
        {{ feedback.loadError }}
      </p>
      <EmptyState
        v-if="empty"
        icon="message"
        text="No feedback yet."
        testid="feedback-empty"
      />
      <ul
        v-else
        class="list"
        aria-label="Feedback, newest first"
      >
        <li
          v-for="item in feedback.items"
          :key="item.id"
          class="row"
          data-testid="feedback-row"
        >
          <div class="head">
            <span
              v-if="item.rating !== null"
              class="rating"
            >{{ item.rating }} / 5</span>
            <RelTime :iso="item.created_at" />
            <span class="context">{{ contextText(item) }}</span>
            <RowMenu
              class="row-actions"
              :label="`More actions for the feedback from ${item.created_at}`"
              :items="[{ key: 'delete', label: 'Delete', tone: 'danger' }]"
              testid="feedback-row-menu"
              @select="askDelete(item)"
            />
          </div>
          <p
            v-if="item.message"
            class="message"
          >
            {{ item.message }}
          </p>
        </li>
      </ul>
      <p
        v-if="feedback.cursor"
        class="more"
      >
        <AppButton
          size="sm"
          :loading="feedback.loading"
          data-testid="feedback-load-more"
          @click="void feedback.loadMore()"
        >
          Load more
        </AppButton>
      </p>
    </main>
    <ConfirmDialog
      :open="pending !== null"
      title="Delete this feedback?"
      confirm-label="Delete"
      :busy="deleting"
      testid="feedback-delete-dialog"
      @confirm="confirmDelete"
      @cancel="pending = null"
    >
      <p class="dialog-text">
        It is deleted for good.
      </p>
      <p
        v-if="deleteError"
        class="err"
        role="alert"
      >
        {{ deleteError }}
      </p>
    </ConfirmDialog>
  </div>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  flex: 1;
  padding: var(--space-3);
}
.main {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  max-width: 960px;
}
.bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
h1 {
  margin: 0;
  font-size: var(--text-xl);
}
.list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin: 0;
  padding: 0;
  list-style: none;
}
.row {
  position: relative;
  padding: var(--space-3);
  padding-right: calc(var(--space-5) + var(--space-5));
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
.head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-sm);
}
.rating {
  font-weight: 600;
}
.context {
  color: var(--muted);
}
.row-actions {
  position: absolute;
  top: var(--space-2);
  right: var(--space-2);
}
.message {
  margin: var(--space-2) 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: var(--text-md);
}
.more,
.dialog-text {
  margin: 0;
}
.err {
  margin: 0;
  color: var(--crit);
  font-size: var(--text-sm);
}
</style>
