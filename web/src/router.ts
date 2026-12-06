import { createRouter, createWebHistory } from "vue-router";
import type { RouterHistory } from "vue-router";
import { useAuthStore } from "./stores/auth";
import AlertsView from "./views/AlertsView.vue";
import DemoLimitView from "./views/DemoLimitView.vue";
import DronesView from "./views/DronesView.vue";
import FleetView from "./views/FleetView.vue";
import LoginView from "./views/LoginView.vue";
import MissionsView from "./views/MissionsView.vue";

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  const router = createRouter({
    history,
    routes: [
      { path: "/", name: "fleet", component: FleetView },
      // Same component as "/": the page (and its socket) stays mounted while the selection moves.
      { path: "/drones/:id", name: "drone", component: FleetView },
      // The drones table. The route named "fleet" is the map page, so this one is "drones".
      { path: "/drones", name: "drones", component: DronesView },
      { path: "/missions", name: "missions", component: MissionsView },
      { path: "/alerts", name: "alerts", component: AlertsView },
      { path: "/login", name: "login", component: LoginView, meta: { public: true } },
      { path: "/demo-limit", name: "demo-limit", component: DemoLimitView, meta: { public: true } },
      { path: "/:rest(.*)*", redirect: "/" },
    ],
  });

  // The one auth guard: every page but the public ones needs a token in memory.
  router.beforeEach(async (to) => {
    const auth = useAuthStore();
    // A reload has no token in memory but may have a refresh cookie: ask once before deciding.
    await auth.restore();
    // The login page is how staff sign in: it never creates a visitor, and a visitor may open it.
    if (to.name === "login") auth.forbidVisitorEntry();
    if (!to.meta.public && !auth.token) {
      // No session at all: on a server with sandboxes on, this makes one (ADR 0019).
      const entry = await auth.enterAsVisitor();
      if (entry === "ok") return true;
      if (entry === "daily_limit") return { name: "demo-limit" };
      return { name: "login", query: to.fullPath === "/" ? {} : { next: to.fullPath } };
    }
    if (to.meta.public && auth.token && !(to.name === "login" && auth.isVisitor)) return { name: "fleet" };
    return true;
  });
  return router;
}
