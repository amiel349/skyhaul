<script setup lang="ts">
// What a visitor sees instead of the fleet while there is no running simulation: the welcome card
// (nothing started yet), starting, stopping, stopped, failed, the busy page, the daily-limit page, or
// that it could not be started or read.
import { computed } from "vue";
import type { components } from "../api/types";
import { useSandboxStore, type ScreenKind } from "../stores/sandbox";
import AppButton from "./AppButton.vue";
import AppIcon, { type IconName } from "./AppIcon.vue";

const sandbox = useSandboxStore();

type RunError = components["schemas"]["SandboxError"];
const WHY: Record<RunError, string> = {
  heartbeat_timeout: "A drone did not report in time.",
  simulator_error: "The simulator could not run it.",
  operation_timeout: "It took too long to start or stop.",
  idle_expired: "It ended after a while without activity.",
  simulator_lost: "The simulator stopped responding.",
};

interface Look {
  title: string;
  text: string;
  /** Shown when nothing is in progress. Starting and stopping use the spinner instead. */
  icon: IconName;
  /** The label of the button that tries or starts again; none while something is under way. */
  action?: string;
  busy?: boolean;
}

const look = computed<Look | null>(() => {
  const kind: ScreenKind | null = sandbox.screen;
  const error = sandbox.sandbox?.error ?? null;
  const message = sandbox.problem?.message ?? "";
  switch (kind) {
    case null:
      return null;
    // A visitor with no live run: nothing starts until they press the button (bots hold no slots).
    case "welcome":
      return {
        title: "Fly a drone fleet",
        text: "A private simulation with five drones, just for you. Nothing to install, no sign-up.",
        icon: "send",
        action: "Start simulation",
      };
    case "starting":
      return {
        title: "Starting your simulation",
        text: "Your drones are on the way. This usually takes a few seconds.",
        icon: "refresh",
        busy: true,
      };
    case "stopping":
      return { title: "Stopping your simulation", text: "Removing its drones.", icon: "refresh", busy: true };
    case "stopped":
      return {
        title: "Simulation stopped",
        text: error ? WHY[error] : "Nothing is running.",
        icon: "info",
        action: "Start again",
      };
    case "failed":
      return {
        title: "Simulation failed",
        text: error ? WHY[error] : "Something went wrong.",
        icon: "alert",
        action: "Start again",
      };
    case "busy":
      return { title: "The demo is busy", text: message, icon: "alert", action: "Try again" };
    case "daily_limit":
      return { title: "Daily simulation limit reached", text: message, icon: "info" };
    case "error":
      return { title: "No simulation", text: message, icon: "alert", action: "Try again" };
  }
  return null;
});
</script>

<template>
  <main
    v-if="look"
    class="screen"
    :data-testid="`sandbox-screen-${sandbox.screen}`"
  >
    <div
      class="card"
      :role="look.busy ? 'status' : undefined"
    >
      <span
        v-if="look.busy"
        class="spin"
        aria-hidden="true"
      />
      <AppIcon
        v-else
        :name="look.icon"
        :size="20"
      />
      <h1>{{ look.title }}</h1>
      <p data-testid="sandbox-screen-text">
        {{ look.text }}
      </p>
      <AppButton
        v-if="look.action"
        variant="primary"
        data-testid="sandbox-screen-action"
        @click="void sandbox.retry()"
      >
        {{ look.action }}
      </AppButton>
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
.spin {
  width: 28px;
  height: 28px;
  border: 3px solid var(--accent);
  border-right-color: transparent;
  border-radius: 50%;
  animation: spin 0.9s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .spin {
    animation: none;
  }
}
</style>
