import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import IconButton from "./IconButton.vue";

const render = (props: Record<string, unknown> = {}) =>
  renderComponent(IconButton, { props: { icon: "close", label: "Close chat", ...props } });
const button = () => page.getByRole("button", { name: "Close chat" });

describe("IconButton", () => {
  it("is a 28 px square named by its label", async () => {
    await render();

    const box = (button().element() as HTMLElement).getBoundingClientRect();
    expect([box.width, box.height]).toEqual([28, 28]);
  });

  it("shows its label as a tooltip on keyboard focus and hides it on Escape", async () => {
    await render();

    await userEvent.tab();
    await expect.element(page.getByText("Close chat", { exact: true })).toBeVisible();
    await userEvent.keyboard("{Escape}");

    await expect.element(page.getByText("Close chat", { exact: true })).not.toBeVisible();
  });

  it("fires click from the mouse and the keyboard", async () => {
    const onClick = vi.fn();
    await render({ onClick });

    await userEvent.click(button());
    await userEvent.keyboard("{Enter}");

    expect(onClick).toHaveBeenCalledTimes(2);
  });

  it("fires no click when disabled", async () => {
    const onClick = vi.fn();
    await render({ disabled: true, onClick });

    await userEvent.click(button(), { force: true });

    await expect.element(button()).toBeDisabled();
    expect(onClick).not.toHaveBeenCalled();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await render();

    expect(await axeViolations()).toEqual([]);
  });
});
