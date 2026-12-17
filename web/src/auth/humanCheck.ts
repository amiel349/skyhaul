/**
 * The human check before a visitor's simulation starts (issue #314): Cloudflare Turnstile.
 *
 * The server says whether it wants one (GET /sandbox/challenge gives the public site key, 404 means
 * no check: local, CI and E2E). When it does, HumanCheck.vue renders one Turnstile widget and
 * provides a token source here; the sandbox store asks it for a fresh token before every start.
 * A token is single-use, so the widget is reset for each one.
 */

/** What the store calls before a start: resolves with a token, rejects when the check fails. */
export type TokenSource = () => Promise<string>;

export class HumanCheckFailed extends Error {
  constructor(reason: string) {
    super(`The human check did not pass: ${reason}`);
    this.name = "HumanCheckFailed";
  }
}

let source: TokenSource | null = null;
/** Callers that asked before the widget was mounted (the store's first start can win that race). */
let waiting: Array<() => void> = [];

/** Register the widget's token source; returns the function that removes it. */
export function provideHumanCheck(next: TokenSource): () => void {
  source = next;
  const ready = waiting;
  waiting = [];
  for (const wake of ready) wake();
  return () => {
    if (source === next) source = null;
  };
}

/** A fresh token, once the widget is there. Rejects with HumanCheckFailed when the check fails. */
export async function humanToken(): Promise<string> {
  if (!source) await new Promise<void>((wake) => waiting.push(wake));
  return (source as TokenSource)();
}

/** For tests and sign-out: forget the source and anyone waiting for it. */
export function resetHumanCheck(): void {
  source = null;
  waiting = [];
}

// --- Cloudflare's script (https://developers.cloudflare.com/turnstile/get-started/client-side-rendering/) ---

export const TURNSTILE_SCRIPT = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";

export interface TurnstileOptions {
  sitekey: string;
  action?: string;
  appearance?: "always" | "execute" | "interaction-only";
  execution?: "render" | "execute";
  callback?: (token: string) => void;
  "error-callback"?: (code: string) => void;
  "expired-callback"?: () => void;
  "timeout-callback"?: () => void;
  "before-interactive-callback"?: () => void;
  "after-interactive-callback"?: () => void;
}

export interface Turnstile {
  render(container: HTMLElement, options: TurnstileOptions): string | undefined;
  execute(widgetId: string): void;
  reset(widgetId: string): void;
  remove(widgetId: string): void;
}

declare global {
  interface Window {
    turnstile?: Turnstile;
  }
}

let loading: Promise<Turnstile> | null = null;

/** Cloudflare's script, added once. Uses window.turnstile when it is already there. */
export function loadTurnstile(): Promise<Turnstile> {
  if (window.turnstile) return Promise.resolve(window.turnstile);
  loading ??= new Promise<Turnstile>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = TURNSTILE_SCRIPT;
    script.async = true;
    script.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new HumanCheckFailed("no widget")));
    script.onerror = () => {
      loading = null; // A later start may try again.
      script.remove();
      reject(new HumanCheckFailed("script not loaded"));
    };
    document.head.append(script);
  });
  return loading;
}
