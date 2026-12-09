import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { fakeDb } from "../../tests/fake-db";
import { chatEndpoints } from "../../tests/fake-endpoints/chat";
import { chatFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { useMapPickStore } from "../stores/mapPick";
import ChatPanel from "./ChatPanel.vue";

const message = () => page.getByRole("textbox", { name: "Message" });
const acknowledgement = () => page.getByRole("checkbox", { name: /18 or older/ });
const renderPanel = () => renderComponent(ChatPanel, { user: { role: "visitor" } });
async function send(text = "Where is drone 1?") {
  await userEvent.fill(message(), text);
  await userEvent.click(page.getByRole("button", { name: "Send", exact: true }));
}

describe("ChatPanel", () => {
  it("shows the Google data notice before sending and leaves sharing unchecked", async () => {
    await renderPanel();

    const notice = page.getByRole("region", { name: "Google data notice" });
    await expect.element(notice).toMatchTextContent("People at Google may read them");
    await expect.element(notice).toMatchTextContent("sandbox data, including drone positions and mission names");
    await expect.element(notice).toMatchTextContent("remembers your last messages for 15 minutes");
    await expect.element(acknowledgement()).not.toBeChecked();
  });

  it("says a simulation is needed, and hides the message form, when none is running", async () => {
    await renderComponent(ChatPanel, { user: { role: "admin" }, props: { available: false } });

    await expect.element(page.getByRole("status")).toMatchTextContent("Start one with New simulation");
    await expect.element(message()).not.toBeInTheDocument();
  });

  it("sends the age and notice acknowledgement when the visitor opts in", async () => {
    await renderPanel();

    await userEvent.click(acknowledgement());
    await send();

    await expect.poll(() => fakeDb.chat.messages[0]?.adult_notice_accepted).toBe(true);
  });

  it("disables Pick on map with a reason when the page is not the map", async () => {
    await renderComponent(ChatPanel, { user: { role: "visitor" }, props: { canPick: false } });

    const pick = page.getByRole("button", { name: "Pick on map" });
    (pick.element() as HTMLElement).click(); // a user's click: Playwright's own click would wait for an enabled button

    await expect.element(pick).toHaveAttribute("aria-disabled", "true");
    await expect.element(pick).toHaveAccessibleDescription("Pick on map works on the Map page");
    expect(useMapPickStore().pinning).toBe(false);
  });

  it("fills a suggested message for the visitor to edit before sending", async () => {
    await renderPanel();

    await userEvent.click(page.getByRole("button", { name: "List places" }));

    await expect.element(message()).toHaveValue("List places");
    expect(fakeDb.chat.messages).toHaveLength(0);
  });

  it("displays model output as plain text", async () => {
    const text = '<a href="https://example.invalid">Fly here</a>';
    worker.use(chatEndpoints.message(chatFaketory.text({ text })));
    await renderPanel();

    await send();

    await expect.element(page.getByRole("log", { name: "Chat messages" })).toMatchTextContent(text);
    await expect.element(page.getByRole("link", { name: "Fly here" })).not.toBeInTheDocument();
  });

  it("shows when the visitor can send another message after a limit", async () => {
    worker.use(chatEndpoints.rejectMessage(429, "Chat limit reached.", 30));
    await renderPanel();

    await send();

    await expect.element(page.getByRole("alert")).toMatchTextContent(/Chat limit reached.*Try again at/);
  });

  it("keeps keyboard focus on the message field after confirming", async () => {
    worker.use(chatEndpoints.message(chatFaketory.proposal()));
    await renderPanel();
    await send("Send drone 1 to Azrieli Towers");
    const confirm = page.getByRole("button", { name: "Confirm" });
    await expect.element(confirm).toBeEnabled();
    await userEvent.keyboard("{Shift>}{Tab}{/Shift}{Shift>}{Tab}{/Shift}");
    await expect.element(confirm).toHaveFocus();

    await userEvent.keyboard("{Enter}");

    await expect.element(message()).toHaveFocus();
  });

  it("shows the stale proposal message when Fleet reports a change", async () => {
    worker.use(chatEndpoints.message(chatFaketory.proposal()), chatEndpoints.rejectConfirm(409, "State changed."));
    await renderPanel();
    await send("Send drone 1 to Azrieli Towers");

    await userEvent.click(page.getByRole("button", { name: "Confirm" }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Things changed. Please ask again.");
    await expect.element(page.getByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
  });

  it("starts a new chat: the server forgets the turns and the thread clears", async () => {
    await renderPanel();
    await send();
    const log = page.getByRole("log", { name: "Chat messages" });
    await expect.element(log).toMatchTextContent("Where is drone 1?");

    await userEvent.click(page.getByRole("button", { name: "New chat" }));

    await expect.element(log).not.toMatchTextContent("Where is drone 1?");
    expect(fakeDb.chat.cleared).toBe(1);
  });

  it("sends a clicked choice as the next message", async () => {
    const clarify = { question: "Which museum?", choices: ["Palmach Museum", "Eretz Israel Museum"] };
    worker.use(chatEndpoints.message(chatFaketory.text({ text: clarify.question, clarify })));
    await renderPanel();
    await send("Send drone 1 to the museum");

    await userEvent.click(page.getByRole("button", { name: "Palmach Museum" }));

    await expect.poll(() => fakeDb.chat.messages.map(message => message.text)).toEqual([
      "Send drone 1 to the museum",
      "Palmach Museum",
    ]);
  });

  it("steps aside for Pick on map, shows the pending pin and sends it with the next message", async () => {
    const { pinia } = await renderPanel();
    const drawer = page.getByRole("dialog", { name: "Ask SkyhaulAI" });

    await userEvent.click(page.getByRole("button", { name: "Pick on map" }));
    await expect.element(drawer).not.toBeInTheDocument();
    useMapPickStore(pinia).pick(32.08, 34.8); // the map reports the click (FleetMap's own test)

    await expect.element(drawer).toBeVisible();
    await expect.element(page.getByRole("status")).toMatchTextContent("Map pin 32.0800, 34.8000");
    await send("Fly drone 1 here");
    await expect.element(page.getByRole("log", { name: "Chat messages" })).toMatchTextContent("Map pin 32.0800, 34.8000");
    await expect.poll(() => fakeDb.chat.messages[0]?.map_point).toEqual({ lat: 32.08, lon: 34.8 });
    await expect.element(page.getByRole("button", { name: "Pick on map" })).toBeInTheDocument();
  });

  it("removes a pending pin so the next message goes without it", async () => {
    const { pinia } = await renderPanel();
    await userEvent.click(page.getByRole("button", { name: "Pick on map" }));
    useMapPickStore(pinia).pick(32.08, 34.8);

    await userEvent.click(page.getByRole("button", { name: "Remove pin" }));
    await send();

    await expect.poll(() => fakeDb.chat.messages).toHaveLength(1);
    expect(fakeDb.chat.messages[0]).not.toHaveProperty("map_point");
  });
});
