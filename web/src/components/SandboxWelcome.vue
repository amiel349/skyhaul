<script setup lang="ts">
// The welcome for a visitor whose last simulation was already over when the page opened (a first visit
// starts one by itself, after the human check): a small card over the map, with the fleet page around
// it. Nothing starts until its button; it goes once the run starts. Every other state of the run shows
// in the header chip and the fleet list.
import { useSandboxStore } from "../stores/sandbox";
import AppButton from "./AppButton.vue";
import AppIcon from "./AppIcon.vue";
import { WELCOME as look } from "./sandboxLook";

const sandbox = useSandboxStore();
</script>

<template>
  <section
    class="card"
    aria-labelledby="sandbox-welcome-title"
    data-testid="sandbox-welcome"
  >
    <AppIcon
      :name="look.icon"
      :size="20"
    />
    <h2 id="sandbox-welcome-title">
      {{ look.title }}
    </h2>
    <p>{{ look.text }}</p>
    <AppButton
      variant="primary"
      data-testid="sandbox-welcome-start"
      @click="void sandbox.retry()"
    >
      {{ look.action }}
    </AppButton>
  </section>
</template>

<style scoped>
.card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-3);
  width: min(380px, calc(100% - 2 * var(--space-4)));
  padding: var(--space-5) var(--space-4);
  text-align: center;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
h2 {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 600;
}
p {
  margin: 0;
  color: var(--muted);
}
</style>
