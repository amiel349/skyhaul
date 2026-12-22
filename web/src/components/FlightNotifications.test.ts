import { page, userEvent } from "vitest/browser";
import { describe, expect, it, onTestFinished, vi } from "vitest";
import { axeViolations } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { chatFaketory, commandFaketory, droneFaketory, missionFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { useCommandNoticesStore } from "../stores/commandNotices";
import { useFleetStore } from "../stores/fleet";
import { useFlightOutcomesStore } from "../stores/flightOutcomes";
import FlightNotifications from "./FlightNotifications.vue";

const bell = () => page.getByRole("button", { name: /^Notifications/ });
const history = () => page.getByRole("region", { name: "Recent notifications" });

async function renderNotifications() {
  fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Courier" }), droneFaketory.build({ id: "d2", name: "Scout" }));
  const view = await renderComponent(FlightNotifications, { route: "/", user: { role: "dispatcher" }, realtime: true });
  await useFleetStore(view.pinia).loadAll();
  const store = useFlightOutcomesStore(view.pinia);
  const failMission = () => store.missionEnded(missionFaketory.build({
    drone_id: "d1", state: "FAILED", ended_at: "2026-01-01T00:01:00Z",
  }), []);
  const notices = useCommandNoticesStore(view.pinia);
  const land = (droneId: string, n: number) => commandFaketory.build({
    id: `00000000-0000-4000-8000-00000000000${n}`, correlation_id: `00000000-0000-4000-8000-00000000010${n}`, drone_id: droneId, type: "LAND",
  });
  const refuse = (command: ReturnType<typeof land>) =>
    fakeSocket.push("command.updated", { ...command, status: "NACKED", nack_reason: "BATTERY_TOO_LOW" });
  return { ...view, failMission, notices, land, refuse };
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

  it("pops up a refused command in the critical tone and opens its drone from Show", async () => {
    const { land, refuse, router } = await renderNotifications();
    const command = land("d1", 1);
    fakeSocket.push("command.updated", command);

    refuse(command);

    await expect.element(page.getByTestId("flight-announcement")).toHaveTextContent("Land refused by Courier: Battery too low");
    await expect.element(page.getByText("Refused")).toHaveAttribute("data-tone", "crit");
    await userEvent.click(page.getByRole("link", { name: "Show Courier" }));
    expect(router.currentRoute.value.params.id).toBe("d1");
  });

  it("keeps a command that got no answer in the bell, with a link that opens its drone", async () => {
    const { land, router } = await renderNotifications();
    const command = land("d1", 1);
    fakeSocket.push("command.updated", command);

    fakeSocket.push("command.updated", { ...command, status: "TIMED_OUT" });
    await userEvent.click(bell());

    await expect.element(history().getByText("No answer", { exact: true })).toBeVisible();
    await userEvent.click(history().getByRole("link", { name: /Land got no answer from Courier/ }));
    expect(router.currentRoute.value.params.id).toBe("d1");
  });

  it("lists the failed drones of a chat request under its summary in the bell", async () => {
    const { notices, land, refuse } = await renderNotifications();
    const [first, second] = [land("d1", 1), land("d2", 2)];
    notices.chatStarted();
    notices.chatFinished("p1", chatFaketory.confirmed({
      accepted: [first, second].map((command) => chatFaketory.accepted({
        step: chatFaketory.step({ operation: "land", drone_id: command.drone_id }),
        command_ids: [command.id],
      })),
    }));
    refuse(first);
    fakeSocket.push("command.updated", { ...second, status: "ACKED" });

    await userEvent.click(bell());

    await expect.element(history().getByRole("link", { name: "Land sent to 2 drones: 1 done, 1 refused" })).toHaveAttribute("href", "/drones/d1");
    await expect.element(history().getByText("Courier: refused, Battery too low")).toBeVisible();
    expect(await axeViolations()).toEqual([]);
  });

  it("clears all notifications from the bell without a confirm, and hides Clear all when empty", async () => {
    const { failMission } = await renderNotifications();
    failMission();
    await userEvent.click(bell());
    const clearAll = history().getByRole("button", { name: "Clear all" });
    const requests: string[] = [];
    const note = ({ request }: { request: Request }) => requests.push(`${request.method} ${request.url}`);
    worker.events.on("request:start", note);
    onTestFinished(() => worker.events.removeListener("request:start", note));

    await userEvent.click(clearAll);

    await expect.element(history().getByText("No notifications yet")).toBeVisible();
    await expect.element(clearAll).not.toBeInTheDocument();
    await expect.element(bell()).toHaveAccessibleName("Notifications");
    await expect.element(bell()).toHaveFocus();
    expect(requests).toEqual([]); // nothing on the server changes
  });

  it("does not bring a cleared event back", async () => {
    const { failMission } = await renderNotifications();
    failMission();
    await userEvent.click(bell());
    await userEvent.click(history().getByRole("button", { name: "Clear all" }));

    failMission();

    await expect.element(history().getByText("No notifications yet")).toBeVisible();
    await expect.element(bell()).toHaveAccessibleName("Notifications");
  });
});
