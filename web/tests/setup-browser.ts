// Global hooks for component tests (Vitest browser project). No test data, no mount helper.
import { createPinia, setActivePinia } from "pinia";
import { afterAll, afterEach, beforeAll, beforeEach, vi } from "vitest";
import "../src/styles/global.css";
import { resetServerClock } from "../src/api/serverClock";
import { fakeEndpoints } from "./fake-endpoints";
import { runResets } from "./reset";
import { worker } from "./worker";

// The app's socket is always the fake one in a component test; `fakeSocket.push` drives it.
vi.mock("../src/realtime/socket", async () => await import("./fake-socket"));

const unhandled: string[] = [];
let errors: unknown[][] = [];

beforeAll(async () => {
  await worker.start({
    serviceWorker: { url: "/mockServiceWorker.js" },
    quiet: true,
    async onUnhandledFrame({ frame, defaults }) {
      // Only API calls matter here; Vite's own module requests pass through untouched.
      const message = await frame.getUnhandledMessage();
      if (!message.includes("/api/")) return;
      unhandled.push(message);
      defaults.error();
    },
  });
});
afterAll(() => worker.stop());

// Every domain's happy path is registered once, for every test. A request with no handler fails the test;
// a test overrides only what it needs with `worker.use(...)`.
beforeAll(() => worker.resetHandlers(...fakeEndpoints));

beforeEach(() => {
  unhandled.length = 0;
  errors = [];
  vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
    errors.push(args);
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  worker.resetHandlers(...fakeEndpoints);
  runResets();
  resetServerClock();
  setActivePinia(createPinia());
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.removeAttribute("data-theme");

  if (unhandled.length > 0) throw new Error(`Request with no fake endpoint: ${unhandled.join(", ")}`);
  if (errors.length > 0) throw new Error(`console.error during the test: ${String(errors[0]?.[0])}`);
});
