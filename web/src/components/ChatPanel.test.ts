import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it, vi } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { chatEndpoints } from "../../tests/fake-endpoints/chat";
import { chatFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { useChatStore } from "../stores/chat";
import { useMapPickStore } from "../stores/mapPick";
import { useSelectionStore } from "../stores/selection";
import ChatPanel from "./ChatPanel.vue";

const message = () => page.getByRole("textbox", { name: "Message" });
const chatLog = () => page.getByRole("log", { name: "Chat messages" });
const acknowledgement = () => page.getByRole("checkbox", { name: /18 or older/ });
const renderPanel = () => renderComponent(ChatPanel, { route: "/", user: { role: "visitor" } });
async function send(text = "Where is drone 1?") {
  await userEvent.fill(message(), text);
  await userEvent.click(page.getByRole("button", { name: "Send", exact: true }));
}

afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow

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

    await expect.element(page.getByTestId("chat-unavailable")).toMatchTextContent("Chat works with your own running simulation");
    await expect.element(page.getByRole("button", { name: "New simulation" })).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Close chat" })).toBeVisible();
    await expect.element(message()).not.toBeInTheDocument();
  });

  it("always says under the message box that SkyhaulAI is AI and can make mistakes, in both modes and with no simulation", async () => {
    const AI = "SkyhaulAI is an AI assistant and can make mistakes.";
    const notice = () => page.getByTestId("chat-ai-notice");
    const view = await renderPanel();

    await expect.element(notice()).toHaveTextContent(AI);
    await expect.element(message()).toHaveAccessibleDescription(AI);
    await expect.element(acknowledgement()).not.toBeChecked(); // the Google notice and Simple mode stay as they are
    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
    }
    await send("List places"); // Simple mode, after the first message
    await expect.element(chatLog()).toMatchTextContent("List places");
    await expect.element(notice()).toBeVisible();
    view.unmount();

    const smart = await renderPanel();
    await userEvent.click(acknowledgement());
    await userEvent.click(page.getByRole("button", { name: "Continue" }));
    await expect.element(notice()).toBeVisible(); // Smart mode, before the first message
    await send("Where is drone 1?");
    await expect.element(chatLog()).toMatchTextContent("Where is drone 1?");
    await expect.element(notice()).toBeVisible();
    smart.unmount();

    await renderComponent(ChatPanel, { user: { role: "visitor" }, props: { available: false } });
    await expect.element(notice()).toBeVisible();
    await expect.element(notice()).toHaveTextContent(AI);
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

  it("puts a request chosen elsewhere in the box, unsent and focused, and leaves the notice as it is", async () => {
    const { pinia } = await renderPanel();

    useChatStore(pinia).openDrawer("Send drone 1 to Azrieli Towers");

    await expect.element(message()).toHaveValue("Send drone 1 to Azrieli Towers");
    await expect.element(message()).toHaveFocus();
    expect(fakeDb.chat.messages).toHaveLength(0);
    await expect.element(page.getByRole("region", { name: "Google data notice" })).toBeVisible();
    await expect.element(acknowledgement()).not.toBeChecked();
  });

  it("displays model output as plain text", async () => {
    const text = '<a href="https://example.invalid">Fly here</a>';
    worker.use(chatEndpoints.message(chatFaketory.text({ text })));
    await renderPanel();

    await send();

    await expect.element(page.getByRole("log", { name: "Chat messages" })).toMatchTextContent(text);
    await expect.element(page.getByRole("link", { name: "Fly here" })).not.toBeInTheDocument();
  });

  // The clock is pinned: on the real one, a run in the 30 s before midnight crossed into the next
  // day, and the time correctly gained its date (CI run 49181908689).
  it("shows when the visitor can send another message after a limit", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 0, 1, 12, 0, 0)); // local midday
    worker.use(chatEndpoints.rejectMessage(429, "Chat limit reached.", 30));
    await renderPanel();

    await send();

    await expect.element(page.getByTestId("chat-status")).toMatchTextContent(/Limit reached, try again at \d{1,2}:\d{2}/);
    await expect.element(page.getByRole("alert")).not.toBeInTheDocument(); // said once, not also in the thread
  });

  it("names the day when the visitor can send again only after midnight", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 0, 1, 23, 59, 45)); // local, 15 s before midnight
    worker.use(chatEndpoints.rejectMessage(429, "Chat limit reached.", 30));
    await renderPanel();

    await send();

    await expect.element(page.getByTestId("chat-status")).toMatchTextContent(/Limit reached, try again at (Jan 2|2 Jan)\b/);
  });

  it("keeps keyboard focus on the message field after confirming", async () => {
    worker.use(chatEndpoints.message(chatFaketory.proposal()));
    await renderPanel();
    await send("Send drone 1 to Azrieli Towers");
    const confirm = page.getByRole("button", { name: /^Confirm / });
    await expect.element(confirm).toBeEnabled();
    (confirm.element() as HTMLElement).focus(); // reached by keyboard in the browser; a component alone starts with no focus
    await expect.element(confirm).toHaveFocus();

    await userEvent.keyboard("{Enter}");

    await expect.element(message()).toHaveFocus();
  });

  it("cancels a proposal locally without confirming it", async () => {
    worker.use(chatEndpoints.message(chatFaketory.proposal()));
    await renderPanel();
    await send("Send drone 1 to Azrieli Towers");

    await userEvent.click(page.getByRole("button", { name: "Cancel proposal" }));

    await expect.element(page.getByRole("heading", { name: "Proposal cancelled" })).toBeVisible();
    await expect.element(page.getByRole("button", { name: /^Confirm / })).not.toBeInTheDocument();
    await expect.element(message()).toHaveFocus();
    expect(fakeDb.chat.confirms).toHaveLength(0);
  });

  it("directs an unsupported simple-mode question to the fleet without offering a flight", async () => {
    worker.use(chatEndpoints.message(chatFaketory.text({
      text: "Chat understands simple commands only right now. Try: Send drone 1 to Azrieli Towers.",
    })));
    await renderPanel();
    await send("How much battery is left?");

    await expect.element(page.getByRole("link", { name: "Open fleet" })).toHaveAttribute("href", "/drones");
    await expect.element(page.getByRole("button", { name: /^Confirm / })).not.toBeInTheDocument();
    await expect.element(message()).toHaveAttribute("placeholder", "Describe a flight action");
  });

  it("opens the selected aircraft from a Simple-mode recovery link and closes the drawer", async () => {
    worker.use(chatEndpoints.message(chatFaketory.text({
      text: "SkyhaulAI is busy, using simple mode. Try: Send drone 1 to Azrieli Towers.",
    })));
    const view = await renderPanel();
    useSelectionStore(view.pinia).select("d2");
    await send("What is the current battery?");

    const link = page.getByRole("link", { name: "Inspect selected aircraft" });
    await expect.element(link).toHaveAttribute("href", "/drones/d2");
    await userEvent.click(link);

    expect(view.emitted().close).toHaveLength(1);
    await expect.poll(() => view.router.currentRoute.value.fullPath).toBe("/drones/d2");
  });

  it("shows the stale proposal message when Fleet reports a change", async () => {
    worker.use(chatEndpoints.message(chatFaketory.proposal()), chatEndpoints.rejectConfirm(409, "State changed."));
    await renderPanel();
    await send("Send drone 1 to Azrieli Towers");

    await userEvent.click(page.getByRole("button", { name: /^Confirm / }));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Things changed. Please ask again.");
    await expect.element(page.getByRole("button", { name: /^Confirm / })).not.toBeInTheDocument();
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
    await expect.element(page.getByTestId("chat-pin")).toMatchTextContent("Map pin 32.0800, 34.8000");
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

  it("closes from the button beside the SkyhaulAI title", async () => {
    const view = await renderPanel();

    await expect.element(page.getByRole("heading", { name: "SkyhaulAI" })).toBeVisible();
    await userEvent.click(page.getByRole("button", { name: "Close chat" }));
    expect(view.emitted().close).toHaveLength(1);
  });

  it("asks to close when Escape is pressed, even if a tooltip is open under the pointer", async () => {
    const view = await renderPanel();
    await expect.element(message()).toHaveFocus();
    await userEvent.hover(page.getByRole("button", { name: "Close chat" }));
    await expect.element(page.getByText("Close chat", { exact: true })).toBeVisible();

    await userEvent.keyboard("{Escape}");

    expect(view.emitted().close).toHaveLength(1);
  });

  it("closes the focused Close tooltip on Escape and leaves the chat open", async () => {
    const view = await renderPanel();
    const close = page.getByRole("button", { name: "Close chat" });
    await userEvent.hover(page.getByRole("heading", { name: "SkyhaulAI" })); // pointer off the button, so hover cannot reopen the tip
    close.element().focus();
    await expect.element(page.getByText("Close chat", { exact: true })).toBeVisible();

    await userEvent.keyboard("{Escape}");

    expect(view.emitted().close).toBeUndefined();
    await expect.element(close).toHaveFocus();
    await expect.element(page.getByText("Close chat", { exact: true })).not.toBeVisible();
  });

  it("folds the consent card to a mode line after Continue, and Change brings it back", async () => {
    await renderPanel();
    await userEvent.click(acknowledgement());

    await userEvent.click(page.getByRole("button", { name: "Continue" }));

    await expect.element(page.getByRole("region", { name: "Google data notice" })).not.toBeInTheDocument();
    await expect.element(page.getByTestId("chat-mode")).toMatchTextContent("Smart mode (Google)");
    await userEvent.click(page.getByRole("button", { name: "Change" }));
    await expect.element(acknowledgement()).toBeChecked();
  });

  it("folds the consent card to simple mode when the first message is sent without consent", async () => {
    await renderPanel();

    await send();

    await expect.element(page.getByTestId("chat-mode")).toMatchTextContent("Simple mode");
  });

  it("says the model is busy in the status line when the reply came in simple mode", async () => {
    worker.use(chatEndpoints.message(chatFaketory.text({ text: "SkyhaulAI is busy, using simple mode.\nYour drone is landed." })));
    await renderPanel();

    await send();

    await expect.element(page.getByTestId("chat-status")).toHaveTextContent("Busy, using simple mode");
  });

  it("starts Pick on map from the crosshair icon button", async () => {
    await renderPanel();

    await userEvent.click(page.getByRole("button", { name: "Pick on map" }));

    expect(useMapPickStore().pinning).toBe(true);
  });

  it("sends with Enter from the keyboard", async () => {
    await renderPanel();
    await userEvent.fill(message(), "Where is drone 1?");

    await userEvent.keyboard("{Enter}");

    await expect.poll(() => fakeDb.chat.messages).toHaveLength(1);
  });

  it("keeps the composer and its icon buttons visible at 390 px wide", async () => {
    await page.viewport(390, 800);
    await renderPanel();

    await expect.element(message()).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Pick on map" })).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Send", exact: true })).toBeVisible();
  });

  it.each(THEMES)("has no accessibility violations with the consent card in the %s theme", async (theme) => {
    useTheme(theme);
    await renderPanel();

    expect(await axeViolations()).toEqual([]);
  });

  it.each(THEMES)("has no accessibility violations with a proposal, a clarify and a limit in the %s theme", async (theme) => {
    useTheme(theme);
    worker.use(chatEndpoints.message(chatFaketory.proposal({ warning: "Battery may not last the trip" })));
    await renderPanel();
    await send("Send drone 1 to Azrieli Towers");
    await expect.element(page.getByRole("button", { name: /^Confirm / })).toBeVisible();
    expect(await axeViolations()).toEqual([]);

    worker.use(chatEndpoints.rejectMessage(429, "Chat limit reached.", 30));
    await send("Again");
    await expect.element(page.getByTestId("chat-status")).toMatchTextContent("Limit reached");
    expect(await axeViolations()).toEqual([]);
  });

  it.each(THEMES)("has no accessibility violations with choices in the %s theme", async (theme) => {
    useTheme(theme);
    const clarify = { question: "Which museum?", choices: ["Palmach Museum", "Eretz Israel Museum"] };
    worker.use(chatEndpoints.message(chatFaketory.text({ text: clarify.question, clarify })));
    await renderPanel();
    await send("Send drone 1 to the museum");
    await expect.element(page.getByRole("button", { name: "Palmach Museum" })).toBeVisible();

    expect(await axeViolations()).toEqual([]);
  });

  it.each(THEMES)("has no accessibility violations in the unavailable state in the %s theme", async (theme) => {
    useTheme(theme);
    await renderComponent(ChatPanel, { user: { role: "admin" }, props: { available: false } });

    expect(await axeViolations()).toEqual([]);
  });

  it("says the simulation is starting, with no New simulation button, while it starts", async () => {
    await renderComponent(ChatPanel, { user: { role: "admin" }, props: { available: false, changing: "starting" } });

    await expect.element(page.getByTestId("chat-unavailable")).toMatchTextContent("Simulation is starting");
    await expect.element(page.getByRole("button", { name: "New simulation" })).not.toBeInTheDocument();
  });

  it("says the simulation is stopping, with no New simulation button, while it stops", async () => {
    await renderComponent(ChatPanel, { user: { role: "admin" }, props: { available: false, changing: "stopping" } });

    await expect.element(page.getByTestId("chat-unavailable")).toMatchTextContent("Simulation is stopping");
    await expect.element(page.getByRole("button", { name: "New simulation" })).not.toBeInTheDocument();
  });

  it("announces the busy line only through the chat log, not a second live region", async () => {
    worker.use(chatEndpoints.message(chatFaketory.text({ text: "SkyhaulAI is busy, using simple mode.\nYour drone is landed." })));
    await renderPanel();

    await send();

    const line = page.getByTestId("chat-status");
    await expect.element(line).toBeVisible();
    expect(line.element().closest("[aria-live]")).toBeNull();
  });

  it.each([
    { what: "the reason of a blocked Pick on map", canPick: false, button: "Pick on map", text: "Pick on map works on the Map page" },
    { what: "the label of Pick on map", canPick: true, button: "Pick on map", text: "Pick on map" },
  ])("shows $what fully inside the drawer, not clipped by it", async ({ canPick, button, text }) => {
    await renderComponent(ChatPanel, { user: { role: "visitor" }, props: { canPick } });

    (page.getByRole("button", { name: button }).element() as HTMLElement).focus();

    const bubble = page.getByText(text, { exact: true }).last();
    await expect.element(bubble).toBeVisible();
    const tip = bubble.element().getBoundingClientRect();
    const drawer = page.getByRole("dialog", { name: "Ask SkyhaulAI" }).element().getBoundingClientRect();
    expect(tip.left).toBeGreaterThanOrEqual(drawer.left);
    expect(tip.right).toBeLessThanOrEqual(drawer.right);
    expect(tip.top).toBeGreaterThanOrEqual(drawer.top);
    expect(tip.bottom).toBeLessThanOrEqual(drawer.bottom);
  });
});
