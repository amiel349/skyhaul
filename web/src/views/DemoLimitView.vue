<script setup lang="ts">
// 429 visitor_daily_limit: this network has used up today's demo sessions.
import AppIcon from "../components/AppIcon.vue";
</script>

<template>
  <main
    class="screen"
    data-testid="demo-limit"
  >
    <div class="card">
      <AppIcon
        name="info"
        :size="20"
      />
      <h1>Daily demo limit reached</h1>
      <p>Your network has started all the demo sessions it can for today. Please come back tomorrow.</p>
      <RouterLink
        :to="{ name: 'login' }"
        data-testid="demo-limit-sign-in"
      >
        Staff sign in
      </RouterLink>
    </div>
  </main>
</template>

<style scoped>
.screen {
  flex: 1;
  display: grid;
  place-items: center;
  min-height: 320px;
  padding: var(--space-4);
}
.card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-3);
  width: min(440px, 100%);
  padding: var(--space-5) var(--space-4);
  text-align: center;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
h1 {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 600;
}
p {
  margin: 0;
  color: var(--muted);
}
a {
  color: var(--accent);
  font-size: var(--text-sm);
  font-weight: 600;
}
</style>
