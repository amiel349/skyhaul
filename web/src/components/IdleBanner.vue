<script setup lang="ts">
// Warns the owner of a running simulation shortly before it is stopped for inactivity. The time is
// the server's idle_expires_at, which any authenticated call moves and sandbox.updated brings; this
// only counts down to it on the server's clock. It sends nothing by itself: a request is activity,
// and a forgotten tab must be able to expire.
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { serverNow } from "../api/serverClock";
import { useAuthStore } from "../stores/auth";
import { useSandboxStore } from "../stores/sandbox";
import AppButton from "./AppButton.vue";

const WARN_BEFORE_MS = 2 * 60_000;

const auth = useAuthStore();
const sandbox = useSandboxStore();

const expiresAt = computed(() => {
  const current = sandbox.sandbox;
  if (!auth.can("sandbox:use") || current?.state !== "RUNNING" || !current.idle_expires_at) return null;
  return Date.parse(current.idle_expires_at);
});

const now = ref(serverNow());
let timer: ReturnType<typeof setInterval> | undefined;
watch(
  expiresAt,
  (at) => {
    clearInterval(timer);
    now.value = serverNow();
    if (at !== null) timer = setInterval(() => (now.value = serverNow()), 1000);
  },
  { immediate: true },
);
onBeforeUnmount(() => clearInterval(timer));

const leftMs = computed(() => (expiresAt.value === null ? null : expiresAt.value - now.value));
const visible = computed(() => leftMs.value !== null && leftMs.value <= WARN_BEFORE_MS);
const secondsLeft = computed(() => Math.max(0, Math.ceil((leftMs.value ?? 0) / 1000)));
const countdown = computed(
  () => `${Math.floor(secondsLeft.value / 60)}:${String(secondsLeft.value % 60).padStart(2, "0")}`,
);

const sending = ref(false);
const failed = ref(false);
watch(visible, () => (failed.value = false));

/** One GET /sandbox: it counts as activity, and its answer carries the new expiry. */
async function keepGoing(): Promise<void> {
  if (sending.value) return;
  sending.value = true;
  failed.value = false;
  failed.value = (await sandbox.refresh()) !== "ok";
  sending.value = false;
}
</script>

<template>
  <section
    v-if="visible"
    class="banner"
    aria-label="Idle warning"
    data-testid="idle-banner"
  >
    <p role="alert">
      Your simulation is about to stop because nothing has happened for a while.
    </p>
    <p
      v-if="secondsLeft > 0"
      class="time"
    >
      Time left:
      <span
        role="timer"
        data-testid="idle-countdown"
      >{{ countdown }}</span>
    </p>
    <p
      v-else
      class="time"
    >
      It can stop at any moment.
    </p>
    <AppButton
      size="sm"
      variant="primary"
      :loading="sending"
      data-testid="idle-keep-going"
      @click="void keepGoing()"
    >
      Keep going
    </AppButton>
    <p
      v-if="failed"
      class="err"
      role="alert"
      data-testid="idle-error"
    >
      Could not reach the server. Try again.
    </p>
  </section>
</template>

<style scoped>
.banner {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 14px;
  padding: 8px 14px;
  background: var(--panel);
  border: 1px solid var(--warn);
  border-radius: var(--radius-lg);
}
p {
  margin: 0;
}
.time {
  font-variant-numeric: tabular-nums;
}
[role="timer"] {
  font-family: var(--font-mono);
  color: var(--warn);
}
.err {
  color: var(--crit);
}
</style>
