<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { safeNext } from "../auth/safeNext";
import { useAuthStore } from "../stores/auth";
import { sandboxesEnabled } from "../stores/sandbox";

const auth = useAuthStore();
const route = useRoute();
const router = useRouter();

const email = ref("");
const password = ref("");
const busy = ref(false);
const error = ref<string | null>(null);
const missing = ref(false);

/** "Try the demo" shows only where the server has sandboxes on. Opening this page creates nothing. */
const demo = ref(false);
const demoBusy = ref(false);
const demoError = ref<string | null>(null);
onMounted(async () => {
  demo.value = auth.isVisitor || (await sandboxesEnabled());
});

async function tryDemo(): Promise<void> {
  demoError.value = null;
  if (!auth.isVisitor) {
    demoBusy.value = true;
    const result = await auth.startVisitor();
    demoBusy.value = false;
    if (result === "daily_limit") {
      await router.push({ name: "demo-limit" });
      return;
    }
    if (result === "off") {
      demo.value = false;
      return;
    }
    if (result !== "ok") {
      demoError.value =
        result === "rate_limited" ? "Too many tries. Wait a minute and try again." : "Could not start the demo";
      return;
    }
  }
  await router.replace({ name: "fleet" });
}

const expired = computed(() => auth.notice === "expired");
// Both inputs are described by the message that is showing, so a screen reader reads it with the field.
const describedBy = computed(() => (missing.value ? "login-missing-msg" : error.value ? "login-error-msg" : undefined));

async function submit(): Promise<void> {
  missing.value = !email.value.trim() || !password.value;
  if (missing.value) return;
  busy.value = true;
  error.value = null;
  const result = await auth.login(email.value.trim(), password.value);
  busy.value = false;
  password.value = "";
  if (result.ok) {
    await router.replace(safeNext(route.query.next));
  } else if (result.reason === "invalid") {
    error.value = "Wrong email or password";
  } else if (result.reason === "rate_limited") {
    error.value =
      result.retryAfterS === undefined
        ? "Try again later"
        : `Try again later (in ${result.retryAfterS} s)`;
  } else {
    error.value = "Cannot reach the server";
  }
}
</script>

<template>
  <main class="login">
    <h1>Skyhaul</h1>
    <p
      v-if="expired"
      role="status"
      data-testid="login-expired"
    >
      Session expired. Sign in again.
    </p>
    <p
      v-else-if="auth.notice === 'demo_rate_limited' || auth.notice === 'demo_failed'"
      role="status"
      data-testid="login-demo-notice"
    >
      {{ auth.notice === "demo_failed" ? "Could not start the demo." : "Too many demo visits. Wait a minute." }}
    </p>
    <p
      v-else-if="auth.notice === 'unreachable'"
      role="status"
      data-testid="login-unreachable"
    >
      Cannot reach the server.
    </p>
    <form
      novalidate
      data-testid="login-form"
      @submit.prevent="submit"
    >
      <label for="login-email">Email</label>
      <input
        id="login-email"
        v-model="email"
        type="email"
        autocomplete="username"
        :aria-describedby="describedBy"
        data-testid="login-email"
      >
      <label for="login-password">Password</label>
      <input
        id="login-password"
        v-model="password"
        type="password"
        autocomplete="current-password"
        :aria-describedby="describedBy"
        data-testid="login-password"
      >
      <p
        v-if="missing"
        id="login-missing-msg"
        role="alert"
        data-testid="login-missing"
      >
        Enter email and password
      </p>
      <p
        v-if="error"
        id="login-error-msg"
        role="alert"
        data-testid="login-error"
      >
        {{ error }}
      </p>
      <button
        type="submit"
        :disabled="busy"
        data-testid="login-submit"
      >
        Sign in
      </button>
    </form>
    <section
      v-if="demo"
      class="demo"
    >
      <p>No account? Try a simulated fleet of your own.</p>
      <button
        type="button"
        :disabled="demoBusy"
        data-testid="login-try-demo"
        @click="void tryDemo()"
      >
        Try the demo
      </button>
      <p
        v-if="demoError"
        role="alert"
        data-testid="login-demo-error"
      >
        {{ demoError }}
      </p>
    </section>
  </main>
</template>

<style scoped>
.login {
  max-width: 22rem;
  margin: 4rem auto;
  padding: 0 1rem;
}
form {
  display: grid;
  gap: 0.5rem;
}
input,
button {
  padding: 0.5rem;
  font: inherit;
  color: var(--ink);
  background: var(--panel-2);
  border: 1px solid var(--control-line);
  border-radius: var(--radius-md);
}
button[type="submit"] {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--on-accent);
  cursor: pointer;
}
.demo {
  display: grid;
  gap: 0.5rem;
  margin-top: 1.5rem;
  padding-top: 1rem;
  border-top: 1px solid var(--line);
}
.demo p {
  margin: 0;
}
.demo button {
  cursor: pointer;
}
button:disabled {
  opacity: 0.55;
}
</style>
