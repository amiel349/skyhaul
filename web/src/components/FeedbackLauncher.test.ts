import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { feedbackEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import FeedbackLauncher from "./FeedbackLauncher.vue";

const render = () => renderComponent(FeedbackLauncher, { route: "/", user: { role: "visitor" } });
const dialog = () => page.getByRole("dialog", { name: "Send feedback" });
const message = () => page.getByLabelText("Message");
const send = () => page.getByRole("button", { name: "Send", exact: true });
const open = () => userEvent.click(page.getByRole("button", { name: "Send feedback" }));

describe("FeedbackLauncher", () => {
  it("sends the rating and the message with the app's context, then thanks the user", async () => {
    await render();
    await open();

    await userEvent.click(page.getByRole("button", { name: "4", exact: true }));
    await userEvent.fill(message(), "  Great map  ");
    await userEvent.click(send());

    await expect.element(page.getByText("Thanks, sent.")).toBeInTheDocument();
    await expect.element(dialog()).not.toBeInTheDocument();
    expect(fakeDb.feedback.sent).toEqual([
      { rating: 4, message: "Great map", context: { route: "fleet", copilot_mode: "simple" } },
    ]);
  });

  it("asks for no personal details, as part of the message's description", async () => {
    await render();
    await open();

    await expect.element(message()).toHaveAccessibleDescription(/Please don't include personal details\./);
  });

  it("offers Send only with a rating or a message of at most 1000 characters", async () => {
    await render();
    await open();
    await expect.element(send()).toBeDisabled();

    await userEvent.fill(message(), "x".repeat(1001));

    await expect.element(page.getByText("1001 / 1000")).toBeInTheDocument();
    await expect.element(send()).toBeDisabled();
    await userEvent.fill(message(), "Fine");
    await expect.element(send()).toBeEnabled();
  });

  it("counts characters as the server does, so an emoji is one", async () => {
    await render();
    await open();

    await userEvent.fill(message(), "🛸".repeat(1000));

    await expect.element(page.getByText("1000 / 1000")).toBeInTheDocument();
    await expect.element(send()).toBeEnabled();
  });

  it("keeps the text and says when to try again after too many sends", async () => {
    worker.use(feedbackEndpoints.sendFailsWith(429, 1800));
    await render();
    await open();

    await userEvent.fill(message(), "Second thought");
    await userEvent.click(send());

    await expect.element(page.getByRole("alert")).toHaveTextContent("You sent a lot of feedback. Try again in 30 min.");
    await expect.element(message()).toHaveValue("Second thought");
  });

  it("hides the thanks after a few seconds", async () => {
    await render();
    await open();
    await userEvent.fill(message(), "Hi");
    vi.useFakeTimers();

    await userEvent.click(send());
    await expect.element(page.getByText("Thanks, sent.")).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(5000);

    await expect.element(page.getByText("Thanks, sent.")).not.toBeInTheDocument();
  });

  it("says Feedback on a wide screen, so visitors notice it", async () => {
    await page.viewport(1280, 800);

    await render();

    await expect.element(page.getByRole("button", { name: "Send feedback" })).toHaveTextContent("Feedback");
    await expect.element(page.getByText("Feedback", { exact: true })).toBeVisible();
  });

  it.each([
    [1100, 28],
    [390, 44],
  ])("keeps only the icon at %i px, with its name, as a %i px square", async (width, size) => {
    await page.viewport(width, 800);

    await render();

    const button = page.getByRole("button", { name: "Send feedback" });
    await expect.element(button).toBeVisible();
    const box = button.element().getBoundingClientRect();
    expect([box.width, box.height]).toEqual([size, size]);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);

    await render();

    expect(await axeViolations()).toEqual([]);
  });
});
