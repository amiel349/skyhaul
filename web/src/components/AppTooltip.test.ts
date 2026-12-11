import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import AppTooltip from "./AppTooltip.vue";

const TRIGGER = "<template #default='slot'><span role='button' tabindex='0' :aria-describedby='slot.id'>Trigger</span></template>";
const render = (text = "What it does") => renderComponent(AppTooltip, { props: { text }, slots: { default: TRIGGER } });
const trigger = () => page.getByRole("button", { name: "Trigger" });
// A hidden tooltip is not in the accessibility tree, so it is found by its text.
const tooltip = () => page.getByText("What it does");

describe("AppTooltip", () => {
  it("shows on hover and hides when the pointer leaves", async () => {
    await render();

    await expect.element(tooltip()).not.toBeVisible();
    await userEvent.hover(trigger());
    await expect.element(tooltip()).toBeVisible();
    await userEvent.unhover(trigger());

    await expect.element(tooltip()).not.toBeVisible();
  });

  it("shows on keyboard focus, is read with the trigger, and closes on Escape", async () => {
    await render();

    await userEvent.tab();
    await expect.element(tooltip()).toBeVisible();
    await expect.element(trigger()).toHaveAccessibleDescription("What it does");
    await userEvent.keyboard("{Escape}");

    await expect.element(tooltip()).not.toBeVisible();
    await expect.element(trigger()).toHaveFocus();
  });

  it("lets Escape reach what is behind when the tooltip is only hovered", async () => {
    const { container } = await render();
    const field = document.createElement("input");
    field.setAttribute("aria-label", "Note");
    container.append(field);
    field.focus();
    const received: KeyboardEvent[] = [];
    container.addEventListener("keydown", (event) => received.push(event));

    await userEvent.hover(trigger());
    await expect.element(tooltip()).toBeVisible();

    await userEvent.keyboard("{Escape}");

    expect(received.map((event) => event.key)).toEqual(["Escape"]);
    expect(received[0]?.defaultPrevented).toBe(false);
    await expect.element(tooltip()).not.toBeVisible();
  });

  it("keeps Escape when the trigger is focused, so it does not reach what is behind", async () => {
    const { container } = await render();
    const received: KeyboardEvent[] = [];
    container.addEventListener("keydown", (event) => received.push(event));

    await userEvent.tab();
    await expect.element(tooltip()).toBeVisible();

    await userEvent.keyboard("{Escape}");

    expect(received).toEqual([]);
    await expect.element(tooltip()).not.toBeVisible();
    await expect.element(trigger()).toHaveFocus();
  });

  it.each(["left", "right"])("stays on screen and above an overflow-clipped panel at the %s edge", async (edge) => {
    const { container } = await render();
    container.style.cssText = `position:fixed; ${edge}:0; bottom:0; overflow:hidden; width:max-content`;
    await userEvent.hover(trigger());

    const tip = tooltip().element();
    const box = tip.getBoundingClientRect();
    expect(box.left).toBeGreaterThanOrEqual(0);
    expect(box.right).toBeLessThanOrEqual(document.documentElement.clientWidth);
    expect(box.bottom).toBeLessThanOrEqual(trigger().element().getBoundingClientRect().top);
    expect(document.elementFromPoint(box.left + 2, box.top + 2)).toBe(tip);
  });

  it("dismisses a focused tooltip when its trigger scrolls out of its panel", async () => {
    const { container } = await render();
    container.style.cssText = "height:48px;overflow:auto";
    const spacer = document.createElement("div");
    spacer.style.height = "150px";
    container.append(spacer);
    (trigger().element() as HTMLElement).focus();
    await expect.element(tooltip()).toBeVisible();

    container.scrollTop = container.scrollHeight;
    await expect.element(tooltip()).not.toBeVisible();
    await expect.element(trigger()).toHaveFocus();
  });

  it("dismisses a focused tooltip when the trigger scrolls behind a sticky header", async () => {
    const { container } = await render();
    container.style.cssText = "height:180px;overflow:auto";
    const header = document.createElement("header");
    header.style.cssText = "position:sticky;top:0;height:48px;z-index:1";
    const spacer = document.createElement("div");
    spacer.style.height = "220px";
    container.prepend(header);
    container.append(spacer);
    (trigger().element() as HTMLElement).focus();
    await expect.element(tooltip()).toBeVisible();

    container.scrollTop = 36;

    await expect.element(tooltip()).not.toBeVisible();
    await expect.element(trigger()).toHaveFocus();
  });

  it("hides when focus leaves", async () => {
    await render();

    await userEvent.tab();
    await userEvent.tab();

    await expect.element(tooltip()).not.toBeVisible();
  });

  it("opens and closes on a tap with a finger", async () => {
    await render();
    const host = trigger().element() as HTMLElement;

    // A touch cannot be driven through userEvent, so the pointer event is dispatched by hand.
    host.dispatchEvent(new PointerEvent("pointerdown", { pointerType: "touch", bubbles: true }));
    await expect.element(tooltip()).toBeVisible();
    host.dispatchEvent(new PointerEvent("pointerdown", { pointerType: "touch", bubbles: true }));

    await expect.element(tooltip()).not.toBeVisible();
  });

  it("renders just its content when it has no text", async () => {
    await render("");

    await expect.element(trigger()).toBeVisible();
    await expect.element(tooltip()).not.toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await render();
    await userEvent.hover(trigger());

    expect(await axeViolations()).toEqual([]);
  });
});
