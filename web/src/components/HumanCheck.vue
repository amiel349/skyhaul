<script setup lang="ts">
// The human check before a visitor's simulation starts (issue #314). One Cloudflare Turnstile widget
// in managed mode: most visitors never see it. It shows as a small card only when Cloudflare wants a
// click, and goes again after it. The sandbox store asks it for a fresh token before every start.
import { onBeforeUnmount, onMounted, ref } from "vue";
import { HumanCheckFailed, loadTurnstile, provideHumanCheck, type Turnstile } from "../auth/humanCheck";

const props = defineProps<{ siteKey: string }>();

/** Cloudflare has nothing for the visitor to do in under this long: the start fails and can be retried. */
const TOKEN_TIMEOUT_MS = 60_000;

const box = ref<HTMLElement | null>(null);
const asking = ref(false);
let widget: { api: Turnstile; id: string } | null = null;
let pending: { resolve: (token: string) => void; reject: (error: Error) => void } | null = null;

function settle(outcome: { token: string } | { error: string }): void {
  const waiting = pending;
  pending = null;
  asking.value = false;
  if (!waiting) return;
  if ("token" in outcome) waiting.resolve(outcome.token);
  else waiting.reject(new HumanCheckFailed(outcome.error));
}

async function ensureWidget(): Promise<{ api: Turnstile; id: string }> {
  if (widget) return widget;
  const api = await loadTurnstile();
  if (!box.value) throw new HumanCheckFailed("unmounted");
  const id = api.render(box.value, {
    sitekey: props.siteKey,
    action: "start-simulation",
    appearance: "interaction-only",
    execution: "execute",
    callback: (token) => settle({ token }),
    "error-callback": (code) => settle({ error: `error ${code}` }),
    "expired-callback": () => settle({ error: "expired" }),
    "timeout-callback": () => settle({ error: "timeout" }),
    "before-interactive-callback": () => (asking.value = true),
    "after-interactive-callback": () => (asking.value = false),
  });
  if (!id) throw new HumanCheckFailed("not rendered");
  widget = { api, id };
  return widget;
}

async function token(): Promise<string> {
  settle({ error: "replaced" }); // One start at a time: an older wait is over.
  let timer: ReturnType<typeof setTimeout> | undefined;
  // The limit covers loading Cloudflare's script too: a stalled request fails the start.
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      settle({ error: "no answer" });
      reject(new HumanCheckFailed("no answer"));
    }, TOKEN_TIMEOUT_MS);
  });
  const answer = (async () => {
    const { api, id } = await ensureWidget();
    return new Promise<string>((resolve, reject) => {
      pending = { resolve, reject };
      api.reset(id); // A token is good for one start: each start runs the check again.
      api.execute(id);
    });
  })();
  try {
    return await Promise.race([answer, timeout]);
  } finally {
    clearTimeout(timer);
    answer.catch(() => {}); // Lost the race: its later failure is not news.
  }
}

let release: () => void = () => {};
onMounted(() => {
  release = provideHumanCheck(token);
});
onBeforeUnmount(() => {
  release();
  settle({ error: "closed" });
  if (widget) widget.api.remove(widget.id);
  widget = null;
});
</script>

<template>
  <!-- Always in the layout (Turnstile runs its invisible check in a shown container); it looks like a
       card only while Cloudflare wants a click. -->
  <section
    class="check"
    :class="{ asking }"
    :aria-labelledby="asking ? 'human-check-title' : undefined"
    data-testid="human-check"
  >
    <template v-if="asking">
      <h2 id="human-check-title">
        One quick check
      </h2>
      <p>Confirm you're a person, and your simulation starts.</p>
    </template>
    <div ref="box" />
  </section>
</template>

<style scoped>
.check {
  position: fixed;
  left: 50%;
  bottom: var(--space-5);
  z-index: 20;
  transform: translateX(-50%);
}
.check.asking {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-2);
  width: min(360px, calc(100vw - 2 * var(--space-4)));
  padding: var(--space-4);
  text-align: center;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-pop);
}
h2 {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
}
p {
  margin: 0;
  color: var(--muted);
}
</style>
