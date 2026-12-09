<script setup lang="ts">
// The Missions side of the right column: one mission's page, or the planner and the list.
import { useAuthStore } from "../stores/auth";
import { useMissionsStore } from "../stores/missions";
import MissionDetail from "./MissionDetail.vue";
import MissionList from "./MissionList.vue";
import MissionPlanner from "./MissionPlanner.vue";

const auth = useAuthStore();
const missions = useMissionsStore();
</script>

<template>
  <section
    class="card"
    aria-labelledby="missions-heading"
    data-testid="mission-panel"
  >
    <h2 id="missions-heading">
      Missions
    </h2>
    <div class="body">
      <MissionDetail v-if="missions.openId" />
      <template v-else>
        <MissionPlanner v-if="auth.can('mission:write')" />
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
  padding: 11px 14px;
  font-size: var(--text-xs);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
  border-bottom: 1px solid var(--line);
}
.body {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 14px;
}
</style>
