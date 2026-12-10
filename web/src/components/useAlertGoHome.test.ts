import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import { computed } from "vue";
import { alertFaketory, userFaketory } from "../../tests/faketories";
import { useAuthStore } from "../stores/auth";
import { useAlertGoHome } from "./useAlertGoHome";

// The behaviour on screen (button, reasons, results) is proved in AlertList.test.ts and AlertsView.test.ts;
// this proves the offer rules by role and alert, which both share.
describe("useAlertGoHome offers", () => {
  beforeEach(() => setActivePinia(createPinia()));

  const home = (role: "dispatcher" | "viewer") => {
    useAuthStore().user = userFaketory.build({ role });
    return useAlertGoHome(computed(() => []));
  };

  it.each(["LOW_BATTERY", "CRITICAL_BATTERY"] as const)("offers Go home on an open %s alert to a dispatcher", (code) => {
    expect(home("dispatcher").offers(alertFaketory.build({ code }))).toBe(true);
  });

  it("does not offer it on other alerts, cleared ones, or to a viewer", () => {
    const dispatcher = home("dispatcher");
    expect(dispatcher.offers(alertFaketory.build({ code: "LINK_LOST" }))).toBe(false);
    expect(dispatcher.offers(alertFaketory.build({ cleared_at: "2026-01-01T00:06:00Z" }))).toBe(false);
    expect(home("viewer").offers(alertFaketory.build())).toBe(false);
  });
});
