import { page, userEvent } from "vitest/browser";
import { describe, expect, it, onTestFinished } from "vitest";
import SUGGESTIONS from "../chat/suggestions.json";
import { useChatStore } from "../stores/chat";
import { useFirstActionStore } from "../stores/firstAction";
import { useFleetStore } from "../stores/fleet";
import { useSandboxStore } from "../stores/sandbox";
import { useSelectionStore } from "../stores/selection";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { commandFaketory, droneFaketory, liveStateFaketory, sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import FirstActionCard from "./FirstActionCard.vue";

const RUN = sandboxFaketory.build({ drone_count: 2 });
const [FIRST, SECOND] = RUN.drone_ids as [string, string];
const NAME = "Sandbox drone 1";

// A visitor's first simulation is up on the Map page; the test plays the server on the socket.
async function renderCard() {
  fakeDb.sandbox.enable(RUN);
  fakeDb.drones.add(
    droneFaketory.build({ id: FIRST, name: NAME, state: liveStateFaketory.build({ flight_state: "FLYING" }) }),
    droneFaketory.build({ id: SECOND, name: "Sandbox drone 2" }),
  );
  const view = await renderComponent(FirstActionCard, { user: { role: "visitor" }, realtime: true });
  await useFleetStore(view.pinia).loadAll();
  useFirstActionStore(view.pinia).onMap = true;
  await useSandboxStore(view.pinia).refresh();
  await expect.element(card()).toBeInTheDocument();
  return view;
}

const card = () => page.getByTestId("first-action");
const button = (name: string | RegExp) => card().getByRole("button", { name });
const outcome = () => card().getByRole("status");
const reply = (status: "ACKED" | "NACKED" | "TIMED_OUT", over = {}) =>
  commandFaketory.build({ id: "cmd-1", drone_id: FIRST, type: "RETURN_HOME", status, ...over });

describe("FirstActionCard", () => {
  it("offers the first order for the selected drone without taking the focus, in both themes", async () => {
    await renderCard();

    await expect.element(card().getByRole("heading")).toHaveTextContent("Your drones are flying. Give your first order.");
    await expect.element(button(`Send ${NAME} home`)).toBeInTheDocument();
    await expect.element(button("Go to… a point on the map")).toBeInTheDocument();
    await expect.element(button("Not now")).toBeInTheDocument();
    expect(document.activeElement).toBe(document.body);
    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
    }
  });

  it("sends the selected drone home, or hands Go to to the drone panel on its Drone tab", async () => {
    const view = await renderCard();
    const selection = useSelectionStore(view.pinia);
    selection.inspector = "missions";

    await userEvent.click(button("Go to… a point on the map"));
    expect([selection.goToRequest, selection.inspector]).toEqual([FIRST, "drone"]);
    await userEvent.click(button(`Send ${NAME} home`));

    await expect.poll(() => fakeDb.commands.requests).toHaveLength(1);
    expect(fakeDb.commands.requests[0]).toMatchObject({ droneId: FIRST, body: { type: "RETURN_HOME" } });
  });

  it("says once that the drone accepted, and stays with the next step until it is closed", async () => {
    const view = await renderCard();
    await userEvent.click(button(`Send ${NAME} home`));
    await expect.element(card()).toHaveAttribute("data-stage", "result");

    fakeSocket.push("command.updated", reply("ACKED"));

    await expect.element(outcome()).toHaveTextContent(`${NAME} accepted Return home.`);
    await expect.element(card().getByTestId("first-action-status")).toHaveAttribute("data-state", "ACKED");
    await expect.element(page.getByRole("status").filter({ hasText: "accepted" })).toHaveLength(1);
    await expect.element(button("Go to… a point on the map")).toBeInTheDocument();
    await userEvent.click(button("Ask SkyhaulAI"));
    expect(useChatStore(view.pinia).drawerOpen).toBe(true);
    await expect.element(card()).not.toBeInTheDocument();
  });

  it("keeps the keyboard on the card after Send home: the result heading takes the focus", async () => {
    await renderCard();
    (button(`Send ${NAME} home`).element() as HTMLElement).focus();

    await userEvent.keyboard("{Enter}");

    await expect.element(card()).toHaveAttribute("data-stage", "result");
    await expect.element(card().getByRole("heading")).toHaveFocus();
  });

  it("moves no focus when a result or the next card arrives by itself", async () => {
    await renderCard();
    const before = document.activeElement;

    fakeSocket.push("command.updated", reply("ACKED")); // sent from the drone panel or the chat
    await expect.element(card()).toHaveAttribute("data-stage", "result");
    fakeSocket.push("command.updated", reply("ACKED", { id: "cmd-2", drone_id: SECOND }));
    await expect.element(card()).toHaveAttribute("data-stage", "chat");

    expect(document.activeElement).toBe(before);
  });

  it("shows why a command did not go through, and offers the order again", async () => {
    await renderCard();
    await userEvent.click(button(`Send ${NAME} home`));
    await expect.element(card()).toHaveAttribute("data-stage", "result");

    fakeSocket.push("command.updated", reply("NACKED", { nack_reason: "BATTERY_TOO_LOW" }));

    await expect.element(outcome()).toHaveTextContent("The drone refused Return home. Battery too low. Pick another drone on the map, or try again.");
    await expect.element(card().getByTestId("first-action-status")).toHaveAttribute("data-state", "NACKED");
    await userEvent.click(button(`Send ${NAME} home`));
    await expect.poll(() => fakeDb.commands.requests).toHaveLength(2);
    fakeSocket.push("command.updated", reply("TIMED_OUT", { id: "cmd-2", created_at: "2026-01-01T00:00:09Z" }));
    await expect.element(outcome()).toMatchTextContent("No reply from the drone to Return home.");
  });

  it("after the second accepted command, offers the chat's own examples, which open the chat unsent", async () => {
    const view = await renderCard();
    fakeSocket.push("command.updated", reply("ACKED"));
    fakeSocket.push("command.updated", reply("ACKED", { id: "cmd-2", drone_id: SECOND }));

    await expect.element(card().getByRole("heading")).toHaveTextContent("Or just ask.");
    await expect.element(card().getByText("SkyhaulAI can plan and fly for you, and asks before anything moves.")).toBeVisible();
    const examples = card().getByTestId("first-action-example");
    await expect.element(examples).toHaveLength(2);
    expect(examples.elements().map((el) => el.textContent?.trim())).toEqual(SUGGESTIONS.simple);
    await userEvent.click(button(SUGGESTIONS.simple[1]!));

    const chat = useChatStore(view.pinia);
    expect([chat.drawerOpen, chat.prefill, chat.turns.length]).toEqual([true, SUGGESTIONS.simple[1], 0]);
    expect(fakeDb.chat.messages).toHaveLength(0);
  });

  it("has 44 px targets on a phone", async () => {
    onTestFinished(() => page.viewport(1280, 800));
    await page.viewport(390, 800);
    await renderCard();

    for (const target of [button(`Send ${NAME} home`), button("Go to… a point on the map"), button("Not now")]) {
      const box = target.element().getBoundingClientRect();
      expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
    }
  });
});
