import { createRouter, createWebHistory } from "vue-router";
import type { RouterHistory } from "vue-router";
import type { Permission } from "./auth/permissions";
import { useAuthStore } from "./stores/auth";
import AlertsView from "./views/AlertsView.vue";
import DemoLimitView from "./views/DemoLimitView.vue";
import DronesView from "./views/DronesView.vue";
import FleetView from "./views/FleetView.vue";
import LoginView from "./views/LoginView.vue";
import FeedbackView from "./views/FeedbackView.vue";
import LogsView from "./views/LogsView.vue";
import MissionsView from "./views/MissionsView.vue";

declare module "vue-router" {
  interface RouteMeta {
    /** The permission a page needs (role-only gating: the server still checks every call). */
    permission?: Permission;
    /** The page fills the window and scrolls inside its own columns (the map page). */
    fill?: boolean;
    /** The page's name in the browser tab: "<title> · Skyhaul" (layout/useDocumentTitle.ts). */
    title?: string;
  }
}

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  const router = createRouter({
    history,
    routes: [
      { path: "/", name: "fleet", component: FleetView, meta: { fill: true, title: "Map" } },
      // Same component as "/": the page (and its socket) stays mounted while the selection moves.
      { path: "/drones/:id", name: "drone", component: FleetView, meta: { fill: true, title: "Map" } },
      // The drones table. The route named "fleet" is the map page, so this one is "drones".
      { path: "/drones", name: "drones", component: DronesView, meta: { title: "Fleet" } },
      { path: "/missions", name: "missions", component: MissionsView, meta: { title: "Missions" } },
      { path: "/alerts", name: "alerts", component: AlertsView, meta: { title: "Alerts" } },
      // Admin only. The guard and the nav hide it by role; the server refuses the calls (403) anyway.
      { path: "/logs", name: "logs", component: LogsView, meta: { permission: "logs:read", title: "Logs" } },
      { path: "/feedback", name: "feedback", component: FeedbackView, meta: { permission: "feedback:read", title: "Feedback" } },
      { path: "/login", name: "login", component: LoginView, meta: { public: true, title: "Sign in" } },
      { path: "/demo-limit", name: "demo-limit", component: DemoLimitView, meta: { public: true, title: "Demo limit" } },
      { path: "/:rest(.*)*", redirect: "/" },
    ],
  });

  // The one auth guard: every page but the public ones needs a token in memory.
  router.beforeEach(async (to) => {
    const auth = useAuthStore();
    const allowed = (permission: Permission | undefined): boolean => permission === undefined || auth.can(permission);
    // A reload has no token in memory but may have a refresh cookie: ask once before deciding.
    await auth.restore();
    // The login page is how staff sign in: it never creates a visitor, and a visitor may open it.
    if (to.name === "login") auth.forbidVisitorEntry();
    if (!to.meta.public && !auth.token) {
      // No session at all: on a server with sandboxes on, this makes one (ADR 0019).
      const entry = await auth.enterAsVisitor();
      if (entry === "ok") return allowed(to.meta.permission) ? true : { name: "fleet" };
      if (entry === "daily_limit") return { name: "demo-limit" };
      return { name: "login", query: to.fullPath === "/" ? {} : { next: to.fullPath } };
    }
    if (to.meta.public && auth.token && !(to.name === "login" && auth.isVisitor)) return { name: "fleet" };
    // A page that needs a permission is for those who hold it; anyone else goes to the map.
    if (!allowed(to.meta.permission)) return { name: "fleet" };
    return true;
  });
  return router;
}
