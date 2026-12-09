import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import RowMenu from "./RowMenu.vue";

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
});
