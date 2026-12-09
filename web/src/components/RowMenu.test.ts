import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import RowMenu from "./RowMenu.vue";

afterEach(() => page.viewport(1280, 800)); // a small-viewport test must not leave the next one small
const ITEMS = [
  { key: "open", label: "Open on map" },
  { key: "rename", label: "Rename" },
  { key: "delete", label: "Delete", tone: "danger" },
];
const render = (props: Record<string, unknown> = {}) =>
  renderComponent(RowMenu, { props: { label: "More actions for Mission 1", items: ITEMS, ...props } });
const trigger = () => page.getByRole("button", { name: "More actions for Mission 1" });
const item = (name: string | RegExp) => page.getByRole("menuitem", { name });

describe("RowMenu", () => {
  it("opens with the mouse and lists its actions", async () => {
    await render();

    await expect.element(trigger()).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(trigger());

    await expect.element(trigger()).toHaveAttribute("aria-expanded", "true");
    await expect.element(item("Open on map")).toBeVisible();
    await expect.element(item("Delete")).toBeVisible();
  });

  it("opens on the first item with ArrowDown and moves with the arrows, wrapping round", async () => {
    await render();

    await userEvent.tab();
    await userEvent.keyboard("{ArrowDown}");
    await expect.element(item("Open on map")).toHaveFocus();
    await userEvent.keyboard("{ArrowDown}");
    await expect.element(item("Rename")).toHaveFocus();
    await userEvent.keyboard("{End}");
    await expect.element(item("Delete")).toHaveFocus();
    await userEvent.keyboard("{ArrowDown}");
    await expect.element(item("Open on map")).toHaveFocus();
    await userEvent.keyboard("{ArrowUp}");

    await expect.element(item("Delete")).toHaveFocus();
  });

  it("opens on the last item with ArrowUp", async () => {
    await render();

    await userEvent.tab();
    await userEvent.keyboard("{ArrowUp}");

    await expect.element(item("Delete")).toHaveFocus();
  });

  it("closes on Escape and returns focus to the button", async () => {
    await render();
    await userEvent.tab();
    await userEvent.keyboard("{ArrowDown}");

    await userEvent.keyboard("{Escape}");

    await expect.element(item("Rename")).not.toBeInTheDocument();
    await expect.element(trigger()).toHaveFocus();
  });

  it("emits the chosen action, closes and returns focus", async () => {
    const onSelect = vi.fn();
    await render({ onSelect });
    await userEvent.tab();
    await userEvent.keyboard("{ArrowDown}{ArrowDown}{Enter}");

    expect(onSelect).toHaveBeenCalledExactlyOnceWith("rename");
    await expect.element(item("Rename")).not.toBeInTheDocument();
    await expect.element(trigger()).toHaveFocus();
  });

  it("closes when a click lands outside", async () => {
    await render();
    await userEvent.click(trigger());

    // Nothing else is on the page to click, so the press outside is dispatched on the body by hand.
    document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));

    await expect.element(item("Rename")).not.toBeInTheDocument();
  });

  it("keeps a disabled action focusable, says why, and does not run it", async () => {
    const onSelect = vi.fn();
    await render({
      onSelect,
      items: [{ key: "delete", label: "Delete", disabled: true, reason: "Abort the mission first" }],
    });
    await userEvent.tab();
    await userEvent.keyboard("{ArrowDown}{Enter}");

    await expect.element(page.getByText("Abort the mission first")).toBeVisible();
    // The reason is part of the item's name, so a screen reader reads it with the label.
    await expect.element(item(/^Delete Abort the mission first$/)).toHaveAttribute("aria-disabled", "true");
    expect(onSelect).not.toHaveBeenCalled();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await render();
    await userEvent.click(trigger());

    expect(await axeViolations()).toEqual([]);
  });

  it("draws a labelled button with a chevron when it is given text, and opens like the ⋯ button", async () => {
    await render({ label: "Abort", text: "Abort", variant: "danger" });

    await expect.element(page.getByRole("button", { name: "Abort" })).toHaveTextContent("Abort");
    await userEvent.tab();
    await userEvent.keyboard("{ArrowDown}");
    await expect.element(item("Open on map")).toHaveFocus();
    await userEvent.keyboard("{Escape}");

    await expect.element(page.getByRole("button", { name: "Abort" })).toHaveFocus();
  });

  it("does not open when it is disabled", async () => {
    await render({ disabled: true });

    await userEvent.click(trigger(), { force: true });

    await expect.element(item("Open on map")).not.toBeInTheDocument();
  });

  it("draws the menu from the button's box, so a scroll box around it cannot clip it", async () => {
    await render();
    await userEvent.click(trigger());

    expect(getComputedStyle(page.getByRole("menu").element()).position).toBe("fixed");
    const box = page.getByRole("menu").element().getBoundingClientRect();
    expect(box.right).toBeLessThanOrEqual(window.innerWidth);
  });

  it("closes when the window is resized, so it is not left behind", async () => {
    await render();
    await userEvent.click(trigger());

    window.dispatchEvent(new Event("resize"));

    await expect.element(item("Open on map")).not.toBeInTheDocument();
  });

  it("opens above a button at the bottom edge of a short window, without scrolling the page or closing itself", async () => {
    await page.viewport(400, 300);
    await renderComponent(RowMenu, {
      props: { label: "More actions for Mission 1", items: ITEMS },
      attrs: { style: "position: absolute; top: 262px; left: 300px" },
    });

    await userEvent.click(trigger());

    await expect.element(item("Open on map")).toHaveFocus();
    const box = page.getByRole("menu").element().getBoundingClientRect();
    expect(box.top).toBeGreaterThanOrEqual(0);
    expect(box.bottom).toBeLessThanOrEqual(window.innerHeight);
    expect(window.scrollY).toBe(0);
  });

  it("keeps a menu with a long item inside the window when its button is at the far left", async () => {
    await page.viewport(400, 600);
    const long = "Abort the mission before deleting it ".repeat(8);
    await renderComponent(RowMenu, {
      props: { label: "More actions for Mission 1", items: [{ key: "delete", label: "Delete", disabled: true, reason: long }] },
      attrs: { style: "position: absolute; top: 20px; left: 0" },
    });

    await userEvent.click(trigger());

    const box = page.getByRole("menu").element().getBoundingClientRect();
    expect(box.left).toBeGreaterThanOrEqual(0);
    expect(box.right).toBeLessThanOrEqual(window.innerWidth);
  });
});
