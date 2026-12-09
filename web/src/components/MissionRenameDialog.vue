<script setup lang="ts">
// Rename a mission from a row's ⋯ menu: a small dialog with the name field (the detail page renames in place).
// Blank clears the name, and the title is then computed from the drone and the stops.
import { ref, watch } from "vue";
import type { Mission } from "../api/types";
import { useMissionsStore } from "../stores/missions";
import ConfirmDialog from "./ConfirmDialog.vue";

const props = defineProps<{
  /** The mission to rename; the dialog is open while there is one. */
  mission: Mission | undefined;
}>();
const emit = defineEmits<{ close: [renamed: boolean] }>();

const missions = useMissionsStore();
const draft = ref("");
const error = ref<string | null>(null);
const busy = ref(false);

// A fresh draft for every mission it opens on.
watch(
  () => props.mission?.id,
  () => {
    draft.value = props.mission?.name ?? "";
    error.value = null;
  },
  { immediate: true },
);

async function save(): Promise<void> {
  const id = props.mission?.id;
  if (!id || busy.value) return;
  busy.value = true;
  const result = await missions.rename(id, draft.value.trim() || null);
  busy.value = false;
  if (result.ok) emit("close", true);
  else error.value = result.fields?.name?.join(", ") ?? result.message;
}
</script>

<template>
  <ConfirmDialog
    :open="mission !== undefined"
    title="Rename the mission"
    confirm-label="Save name"
    confirm-variant="primary"
    :busy="busy"
    testid="mission-rename-dialog"
    @confirm="save"
    @cancel="emit('close', false)"
  >
    <div class="field">
      <label for="mission-rename-dialog-input">Mission name</label>
      <input
        id="mission-rename-dialog-input"
        v-model="draft"
        type="text"
        autocomplete="off"
        maxlength="80"
        autofocus
        :aria-invalid="error ? 'true' : 'false'"
        :aria-describedby="error ? 'mission-rename-dialog-error' : 'mission-rename-dialog-help'"
        data-testid="mission-rename-dialog-input"
        @keydown.enter.prevent="save"
      >
      <span
        id="mission-rename-dialog-help"
        class="muted"
      >Leave it empty to use the computed title.</span>
      <span
        v-if="error"
        id="mission-rename-dialog-error"
        class="err"
        role="alert"
        data-testid="mission-rename-dialog-error"
      >{{ error }}</span>
    </div>
  </ConfirmDialog>
</template>

<style scoped>
.field {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}
label {
  font-size: var(--text-xs);
  color: var(--muted);
}
input {
  width: 100%;
  min-width: 0;
  background: var(--panel-2);
  color: var(--ink);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
  padding: var(--space-1) var(--space-2);
  font: inherit;
  font-size: var(--text-sm);
}
input[aria-invalid="true"] {
  border-color: var(--crit);
}
.muted {
  font-size: var(--text-xs);
  color: var(--muted);
}
.err {
  font-size: var(--text-xs);
  color: var(--crit);
}
</style>
