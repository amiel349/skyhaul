import type { paths as CopilotPaths } from "@contracts/api/copilot-api.v1";
import createClient, { type Middleware } from "openapi-fetch";
import { noteServerDate } from "./serverClock";
import type { paths } from "./types";

// The API client does not import the stores (they import it): the auth store registers
// how to read the token, how to refresh it and what to do when the session is over.
interface AuthHooks {
  getToken: () => string | null;
  /** One single-flight refresh of the session; true when a new access token is in place. */
  refresh: () => Promise<boolean>;
  onUnauthorized: () => void;
  /** A signed-in call was refused (403): the user's role may have changed on the server. */
  onForbidden: () => void;
}

let hooks: AuthHooks = {
  getToken: () => null,
  refresh: async () => false,
  onUnauthorized: () => {},
  onForbidden: () => {},
};

export function configureApi(next: AuthHooks): void {
  hooks = next;
}

/** Marks the reads the app makes by itself: the API does not count them as sandbox activity (issue 123). */
export const AUTOMATIC_HEADER = "X-Skyhaul-Automatic";
let automaticDepth = 0;

/**
 * Runs `work` with every API request it starts marked as automatic, such as the resync after a
 * reconnect or a token refresh, so a forgotten tab still idles out. A click that lands while it
 * runs is marked too; it only misses one activity write, which the next request makes up.
 */
export async function automatically<T>(work: () => Promise<T>): Promise<T> {
  automaticDepth++;
  try {
    return await work();
  } finally {
    automaticDepth--;
  }
}

// The calls that may need a retry, by request id: a copy of the request (its body is spent once
// sent) and the token it carried.
const inflight = new Map<string, { request: Request; token: string }>();

// /auth/* authenticates itself with the cookie and the CSRF header: never refreshed, never retried.
// /auth/me is an ordinary call with the access token.
const isAuthCall = (request: Request): boolean => {
  const { pathname } = new URL(request.url);
  return pathname.startsWith("/api/v1/auth/") && pathname !== "/api/v1/auth/me";
};

const authMiddleware: Middleware = {
  onRequest({ request, id }) {
    const token = hooks.getToken();
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    if (automaticDepth > 0) request.headers.set(AUTOMATIC_HEADER, "1");
    if (token && !isAuthCall(request)) inflight.set(id, { request: request.clone(), token });
    return request;
  },
  async onResponse({ id, response }) {
    noteServerDate(response);
    const sent = inflight.get(id);
    inflight.delete(id);
    if (sent?.request.signal.aborted) return response;
    if (response.status === 403 && sent) hooks.onForbidden();
    // No entry: a /auth/* call, or no token (a 401 then is a failed login, not an expired session).
    if (response.status !== 401 || !sent) return response;

    // A call that carried an older token than the store holds now has a newer one to use; otherwise refresh.
    if (hooks.getToken() === sent.token && !(await hooks.refresh())) {
      if (!sent.request.signal.aborted) hooks.onUnauthorized();
      return response;
    }
    const fresh = hooks.getToken();
    if (!fresh || sent.request.signal.aborted) return response;
    sent.request.headers.set("Authorization", `Bearer ${fresh}`);
    const retried = await globalThis.fetch(sent.request);
    if (retried.status === 401 && !sent.request.signal.aborted) hooks.onUnauthorized();
    return retried;
  },
  onError({ id }) {
    inflight.delete(id);
  },
};

// Same origin everywhere (Vite proxy in dev, one ingress in production).
const options = {
  baseUrl: new URL("/api/v1", window.location.origin).toString(),
  // Resolve fetch per call, not at import time, so a test's network mock can take over.
  fetch: (request: Request) => globalThis.fetch(request),
};

export const api = createClient<paths>(options);
api.use(authMiddleware);

/** The same client without a session: it never sends the access token. */
export const anonymousApi = createClient<paths>(options);

/** Copilot shares the Fleet session and refresh middleware, with its own OpenAPI contract. */
export const copilotApi = createClient<CopilotPaths>({
  ...options,
  baseUrl: new URL("/api/v1/copilot", window.location.origin).toString(),
});
copilotApi.use(authMiddleware);
