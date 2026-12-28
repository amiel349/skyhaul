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
/** Its height while shown (0 when not): on a phone the chat drawer sits under it (App.vue). */
const emit = defineEmits<{ height: [px: number] }>();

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
const root = ref<HTMLElement | null>(null);
watch(root, (element, _, onCleanup) => {
  if (!element) {
    emit("height", 0);
    return;
  }
  const observer = new ResizeObserver(() => emit("height", element.offsetHeight));
  observer.observe(element);
  onCleanup(() => observer.disconnect());
}, { flush: "post" });
onBeforeUnmount(() => emit("height", 0));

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
    ref="root"
    class="banner"
    aria-label="Idle warning"
    data-testid="idle-banner"
  >
    <span
      class="sr"
      role="alert"
    >Your simulation is about to stop because nothing has happened for a while.</span>
    <p class="line">
      <template v-if="secondsLeft > 0">
        Stops in
        <span
          role="timer"
          data-testid="idle-countdown"
        >{{ countdown }}</span>
        for inactivity
      </template>
      <template v-else>
        Stops for inactivity at any moment
      </template>
      <span aria-hidden="true">·</span>
      <AppButton
        size="sm"
        variant="primary"
        :loading="sending"
        data-testid="idle-keep-going"
        @click="void keepGoing()"
      >
        Keep going
      </AppButton>
    </p>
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
  justify-content: center;
  flex-wrap: wrap;
  gap: var(--space-1) var(--space-3);
  min-height: 36px;
  padding: var(--space-1) var(--space-4);
  background: var(--tint-warn);
  color: var(--ink);
  border-bottom: 1px solid var(--warn);
  font-size: var(--text-sm);
}
/* A phone's page scrolls under the header: the warning stays with it, above an open chat drawer. */
@media (max-width: 1000px) {
  .banner {
    position: sticky;
    top: var(--topbar-h);
    z-index: 1050;
  }
}
p {
  margin: 0;
}
.line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
}
[role="timer"] {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
  color: var(--warn);
}
.err {
  color: var(--crit);
}
.sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
</style>
