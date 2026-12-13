<script setup lang="ts">
// The Missions side of the right column: one mission's page, or the planner and the list.
import { useSelectionStore } from "../stores/selection";
import { useAuthStore } from "../stores/auth";
import { useMissionsStore } from "../stores/missions";
import MissionDetail from "./MissionDetail.vue";
import MissionList from "./MissionList.vue";
import MissionPlanner from "./MissionPlanner.vue";

const selection = useSelectionStore();
const auth = useAuthStore();
const missions = useMissionsStore();
</script>

<template>
  <section
    class="card"
    :aria-labelledby="missions.openId ? 'mission-heading' : 'missions-heading'"
    data-testid="mission-panel"
  >
    <h2
      v-if="!missions.openId"
      id="missions-heading"
    >
      Missions
    </h2>
    <div class="body">
      <MissionDetail v-if="missions.openId" />
      <template v-else>
        <!-- A save finishing for an old aircraft must not reopen its route. -->
        <MissionPlanner
          v-if="auth.can('mission:write')"
          :key="selection.selectedId ?? undefined"
        />
        <MissionList />
      </template>
    </div>
  </section>
</template>

<style scoped>
.card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  min-width: 0;
}
h2 {
  margin: 0;
  padding: var(--space-3) var(--space-4);
  font-size: var(--text-lg);
  font-weight: 600;
  border-bottom: 1px solid var(--line);
}
.body {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-4);
}
</style>
