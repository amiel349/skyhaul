// The browser tab's title follows the page: "Map · Skyhaul", and "(3) Map · Skyhaul" while the bell has
// unread notifications. index.html's static "Skyhaul" covers the first paint, before the router runs.
import { watchEffect } from "vue";
import { useRoute } from "vue-router";
import { useFlightOutcomesStore } from "../stores/flightOutcomes";

const APP_NAME = "Skyhaul";

/** The tab title for a page name (from the route's meta.title) and the bell's unread count. */
function documentTitle(page: string | undefined, unread: number): string {
  const name = page ? `${page} · ${APP_NAME}` : APP_NAME;
  return unread > 0 ? `(${unread}) ${name}` : name;
}

/** Keeps document.title in step with the current route and the bell. Call once, from App.vue. */
export function useDocumentTitle(): void {
  const route = useRoute();
  const outcomes = useFlightOutcomesStore();
  watchEffect(() => {
    document.title = documentTitle(route.meta.title, outcomes.unread);
  });
}
