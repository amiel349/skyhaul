import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { renderComponent } from "../../tests/render";
import ChatClarify from "./ChatClarify.vue";

const choices = () => page.getByRole("group", { name: "Answer choices" });

describe("ChatClarify", () => {
  it("offers each choice as a button and emits the clicked one", async () => {
    const view = await renderComponent(ChatClarify, {
      props: { choices: ["Palmach Museum", "Eretz Israel Museum"], disabled: false },
    });

    await userEvent.click(choices().getByRole("button", { name: "Eretz Israel Museum" }));

    expect(view.emitted().choose).toEqual([["Eretz Israel Museum"]]);
  });

  it("shows a choice with markup as plain text", async () => {
    const choice = '<img src=x onerror="alert(1)">Drone 1';

    await renderComponent(ChatClarify, { props: { choices: [choice, "Drone 2"], disabled: false } });

    await expect.element(choices().getByRole("button", { name: choice })).toBeInTheDocument();
    await expect.element(page.getByRole("img")).not.toBeInTheDocument();
  });

  it("blocks the choices while a message is on its way", async () => {
    await renderComponent(ChatClarify, { props: { choices: ["Drone 1", "Drone 2"], disabled: true } });

    await expect.element(choices().getByRole("button", { name: "Drone 1" })).toBeDisabled();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderComponent(ChatClarify, { props: { choices: ["Drone 1", "Drone 2"], disabled: false } });

    expect(await axeViolations()).toEqual([]);
  });
});
