<script setup lang="ts">
// 429 visitor_daily_limit: this network has used up today's demo sessions.
</script>

<template>
  <main
    class="limit"
    data-testid="demo-limit"
  >
    <h1>Daily demo limit reached</h1>
    <p>Your network has started all the demo sessions it can for today. Please come back tomorrow.</p>
    <RouterLink
      :to="{ name: 'login' }"
      data-testid="demo-limit-sign-in"
    >
      Staff sign in
    </RouterLink>
  </main>
</template>

<style scoped>
.limit {
  max-width: 26rem;
  margin: 4rem auto;
  padding: 0 1rem;
}
a {
  color: var(--accent);
}
</style>
