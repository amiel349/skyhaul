import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { api, configureApi } from "../api/client";
import type { User } from "../api/types";
import { roleAllows, type Permission } from "../auth/permissions";
import { closeFleetSocket, reconnectFleetSocket } from "../realtime/socket";
import { useAlertsStore } from "./alerts";
import { useCommandsStore } from "./commands";
import { useConnectionStore } from "./connection";
import { useEtaStore } from "./eta";
import { useFleetStore } from "./fleet";
import { useFleetFilterStore } from "./fleetFilter";
import { useFeedbackStore } from "./feedback";
import { useLogsStore } from "./logs";
import { useMapPickStore } from "./mapPick";
import { useMissionsStore } from "./missions";
import { useSandboxStore } from "./sandbox";
import { useSelectionStore } from "./selection";

export type LoginResult =
  | { ok: true }
  | { ok: false; reason: "invalid" | "rate_limited" | "unreachable"; retryAfterS?: number };

/** "denied": the server says there is no session (401). "failed": it did not say (429, 5xx, ...). */
type RefreshOutcome = "ok" | "denied" | "failed" | "unreachable";

/** "off": sandboxes are disabled on this server (404). */
export type VisitorResult = "ok" | "off" | "daily_limit" | "rate_limited" | "unreachable" | "failed";
/** "skipped": this page load must not start a visitor session by itself. */
export type EntryResult = VisitorResult | "skipped";

const REFRESH_LEAD_S = 60;
const CSRF_COOKIE = "skyhaul_csrf";

/** The CSRF token the server also sets in a readable cookie, so a reload can still send it (ADR 0018). */
function readCsrfCookie(): string | null {
  const pair = document.cookie.split("; ").find((part) => part.startsWith(`${CSRF_COOKIE}=`));
  return pair ? decodeURIComponent(pair.slice(CSRF_COOKIE.length + 1)) : null;
}

// The access token lives here, in memory, and nowhere else (ADR 0015). The refresh token is an
// httpOnly cookie this code never sees; only the CSRF token is kept (also in memory).
export const useAuthStore = defineStore("auth", () => {
  const token = ref<string | null>(null);
  const user = ref<User | null>(null);
  const csrfToken = ref<string | null>(null);
  const notice = ref<"expired" | "unreachable" | "demo_rate_limited" | "demo_failed" | null>(null);
  const isVisitor = computed(() => user.value?.role === "visitor");
  let refreshTimer: ReturnType<typeof setTimeout> | undefined;
  let inflight: Promise<RefreshOutcome> | null = null;
  let restoring: Promise<void> | null = null;
  /** True once the server said this page load has no session to restore. */
  let noSession = false;
  /**
   * The demo may start a visitor session by itself once per page load, and never after the login
   * page was opened or somebody was signed out: leaving must not quietly make a new visitor.
   */
  let mayEnterAsVisitor = true;
  let entering: Promise<EntryResult> | null = null;
  let reloadingUser: Promise<void> | null = null;
  // Bumped by logout: a refresh that finishes after it must not sign the user back in.
  let generation = 0;

  /** Whether the signed-in user's role has `permission`; false when signed out. */
  const can = (permission: Permission): boolean => user.value !== null && roleAllows(user.value.role, permission);

  function startSession(data: { access_token: string; expires_in: number; csrf_token: string; user: User }): void {
    // Somebody else now (another tab signed in, or staff signed in over a visitor): nothing carries over.
    if (user.value && user.value.id !== data.user.id) clearData();
    token.value = data.access_token;
    user.value = data.user;
    csrfToken.value = data.csrf_token;
    notice.value = null;
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => void refreshBeforeExpiry(), Math.max(0, data.expires_in - REFRESH_LEAD_S) * 1000);
  }

  async function refreshBeforeExpiry(): Promise<void> {
    if ((await refresh()) !== "ok") logout("expired");
  }

  async function requestRefresh(): Promise<RefreshOutcome> {
    const started = generation;
    // Two tries at most: a 409 refresh_superseded means another request rotated the cookie first.
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        // The cookie is the freshest copy: another tab may have rotated since this tab last refreshed.
        const csrf = readCsrfCookie() ?? csrfToken.value ?? "";
        const { data, response } = await api.POST("/auth/refresh", { params: { header: { "X-CSRF-Token": csrf } } });
        if (started !== generation) return "failed";
        if (data) {
          startSession(data);
          reconnectFleetSocket(); // the socket's session ends with the token it connected with
          return "ok";
        }
        if (response.status !== 409) return response.status === 401 ? "denied" : "failed";
      } catch {
        return "unreachable";
      }
    }
    return "failed";
  }

  /** Single-flight: callers at the same time share one request; other tabs wait on a Web Lock. */
  function refresh(): Promise<RefreshOutcome> {
    inflight ??= (async () => {
      try {
        return navigator.locks
          ? await navigator.locks.request("skyhaul-refresh", requestRefresh)
          : await requestRefresh();
      } finally {
        inflight = null;
      }
    })();
    return inflight;
  }

  /** Once, before the router guard decides: turn the refresh cookie of a reload into a session. */
  function restore(): Promise<void> {
    restoring ??= (async () => {
      if (token.value) return;
      const outcome = await refresh();
      noSession = outcome === "denied";
      if (outcome === "unreachable") notice.value = "unreachable";
    })();
    return restoring;
  }

  /** A passwordless session of the public demo (ADR 0019). */
  async function startVisitor(): Promise<VisitorResult> {
    try {
      const { data, error, response } = await api.POST("/auth/visitor", { body: {} });
      if (data) {
        startSession(data);
        return "ok";
      }
      if (response.status === 404) return "off";
      if (response.status !== 429) return "failed";
      return error?.error === "visitor_daily_limit" ? "daily_limit" : "rate_limited";
    } catch {
      return "unreachable";
    }
  }

  function forbidVisitorEntry(): void {
    mayEnterAsVisitor = false;
  }

  /** The way into the demo for somebody with no session. The router guard calls it after restore(). */
  function enterAsVisitor(): Promise<EntryResult> {
    if (entering) return entering;
    if (!mayEnterAsVisitor || !noSession) return Promise.resolve("skipped");
    forbidVisitorEntry();
    entering = startVisitor()
      .then((result) => {
        if (result === "rate_limited") notice.value = "demo_rate_limited";
        else if (result === "failed") notice.value = "demo_failed";
        else if (result === "unreachable") notice.value = "unreachable";
        return result;
      })
      .finally(() => {
        entering = null;
      });
    return entering;
  }

  /** Read the user again (GET /auth/me), so the controls follow a role changed on the server. */
  function refreshUser(): Promise<void> {
    reloadingUser ??= (async () => {
      const started = generation;
      try {
        const { data } = await api.GET("/auth/me");
        if (data && started === generation && user.value?.id === data.id) user.value = data;
      } catch {
        // The next refresh of the session carries the user too.
      } finally {
        reloadingUser = null;
      }
    })();
    return reloadingUser;
  }

  async function login(email: string, password: string): Promise<LoginResult> {
    try {
      const { data, response } = await api.POST("/auth/login", { body: { email, password } });
      if (data) {
        startSession(data);
        return { ok: true };
      }
      if (response.status === 429) {
        const retry = Number(response.headers.get("Retry-After"));
        return {
          ok: false,
          reason: "rate_limited",
          retryAfterS: Number.isFinite(retry) ? retry : undefined,
        };
      }
      return { ok: false, reason: "invalid" };
    } catch {
      return { ok: false, reason: "unreachable" };
    }
  }

  /** Forget everything that belongs to the signed-in user. An expired session keeps the feedback draft:
   *  the same person signs in again to send it. */
  function clearData(reason?: "expired"): void {
    useSandboxStore().reset();
    useFleetStore().clear();
    useEtaStore().clear();
    useSelectionStore().reset();
    useMapPickStore().reset();
    useFleetFilterStore().reset();
    useCommandsStore().reset();
    useAlertsStore().reset();
    useMissionsStore().reset();
    useLogsStore().reset();
    useFeedbackStore().reset({ keepDraft: reason === "expired" });
  }

  /** Clear every store. `signOut` is the user's logout; this alone is what a dead session needs. */
  function logout(reason?: "expired"): void {
    generation++;
    forbidVisitorEntry();
    clearTimeout(refreshTimer);
    closeFleetSocket();
    token.value = null;
    user.value = null;
    csrfToken.value = null;
    notice.value = reason ?? null;
    clearData(reason);
    useConnectionStore().set("offline");
  }

  /** The user's logout: end the session on the server (revokes the refresh cookie), then clear the stores. */
  async function signOut(): Promise<void> {
    try {
      await api.POST("/auth/logout", { params: { header: { "X-CSRF-Token": readCsrfCookie() ?? csrfToken.value ?? "" } } });
    } catch {
      // The server cannot be reached: still leave. The refresh cookie dies on its own after 7 days.
    }
    logout();
  }

  configureApi({
    getToken: () => token.value,
    refresh: async () => (await refresh()) === "ok",
    onUnauthorized: () => logout("expired"),
    onForbidden: () => void refreshUser(),
  });

  return {
    token,
    user,
    notice,
    isVisitor,
    can,
    login,
    logout,
    signOut,
    refresh,
    restore,
    startVisitor,
    enterAsVisitor,
    forbidVisitorEntry,
    refreshUser,
  };
});
