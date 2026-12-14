import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { axeViolations } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { droneFaketory, missionFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { useFleetStore } from "../stores/fleet";
import { useFlightOutcomesStore } from "../stores/flightOutcomes";
import FlightNotifications from "./FlightNotifications.vue";

const bell = () => page.getByRole("button", { name: /^Notifications/ });
const history = () => page.getByRole("region", { name: "Recent notifications" });

async function renderNotifications() {
  fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier" }));
  const view = await renderComponent(FlightNotifications, { route: "/", user: { role: "dispatcher" } });
  await useFleetStore(view.pinia).loadAll();
  const store = useFlightOutcomesStore(view.pinia);
  const failMission = () => store.missionEnded(missionFaketory.build({
    drone_id: "d1", state: "FAILED", ended_at: "2026-01-01T00:01:00Z",
  }), []);
  return { ...view, failMission };
}

describe("FlightNotifications", () => {
  it("opens an empty bell with the keyboard and returns focus on Escape", async () => {
    await renderNotifications();

    (bell().element() as HTMLElement).focus();
    await userEvent.keyboard("{Enter}");
    await expect.element(history().getByText("No notifications yet")).toBeVisible();
    await userEvent.keyboard("{Escape}");

    await expect.element(history()).not.toBeInTheDocument();
    await expect.element(bell()).toHaveFocus();
  });

  it("shows the unread count and marks a critical mission failure read when opened", async () => {
    const { failMission } = await renderNotifications();
    failMission();
    await expect.element(bell()).toHaveAccessibleName("Notifications, 1 unread");

    await userEvent.click(bell());

    await expect.element(bell()).toHaveAccessibleName("Notifications");
    await expect.element(history().getByText("Mission failed")).toHaveAttribute("data-tone", "crit");
    expect(await axeViolations()).toEqual([]);
  });

  it("shows an announced toast once for six seconds and leaves the event in history", async () => {
    const { failMission } = await renderNotifications();
    vi.useFakeTimers();
    failMission();
    const show = page.getByRole("link", { name: "Show Courier" });
    await expect.element(show).toHaveAttribute("href", "/drones/d1");
    const announcement = page.getByTestId("flight-announcement");
    await expect.element(announcement).toHaveAttribute("aria-live", "polite");
    await expect.element(announcement).toHaveTextContent("Mission failed · Courier");

    await vi.advanceTimersByTimeAsync(6000);
    failMission();

    await expect.element(show).not.toBeInTheDocument();
    await expect.element(bell()).toHaveAccessibleName("Notifications, 1 unread");
  });

  it("opens the drone from Show", async () => {
    const { failMission, router } = await renderNotifications();
    failMission();

    await userEvent.click(page.getByRole("link", { name: "Show Courier" }));

    expect(router.currentRoute.value.params.id).toBe("d1");
  });
});
