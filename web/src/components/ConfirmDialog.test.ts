import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { renderComponent } from "../../tests/render";
import ConfirmDialog from "./ConfirmDialog.vue";

const props = { open: false, title: "Remove this alert?", confirmLabel: "Remove" };
const slots = { default: "It is removed for everyone." };
const dialog = () => page.getByRole("dialog", { name: "Remove this alert?" });

/**
 * Mounted closed and then opened, as the app does it. (The test renderer moves the nodes after mounting,
 * and a moved dialog stops being modal.)
 */
async function renderOpen(more: Record<string, unknown> = {}) {
  const view = await renderComponent(ConfirmDialog, { props: { ...props, ...more }, slots });
  await view.rerender({ open: true });
  return view;
}

describe("ConfirmDialog", () => {
  it("is a named and described modal dialog with Cancel focused and a danger confirm button", async () => {
    await renderOpen();

    await expect.element(dialog()).toHaveAccessibleDescription("It is removed for everyone.");
    expect(dialog().element().tagName).toBe("DIALOG");
    expect(dialog().element().matches(":modal")).toBe(true);
    await expect.element(page.getByRole("button", { name: "Cancel" })).toHaveFocus();
    // The confirm is the one solid critical button. Cancel stays a ghost, with no fill.
    const probe = document.body.appendChild(document.createElement("span"));
    probe.style.backgroundColor = "var(--crit)";
    const critical = getComputedStyle(probe).backgroundColor;
    probe.remove();
    const confirm = page.getByRole("button", { name: "Remove" }).element();
    const cancel = page.getByRole("button", { name: "Cancel" }).element();
    expect(getComputedStyle(confirm).backgroundColor).toBe(critical);
    expect(getComputedStyle(cancel).backgroundColor).toBe("rgba(0, 0, 0, 0)");
  });

  it("asks to close on Escape and on an outside click, never confirming; a click inside does nothing", async () => {
    const view = await renderOpen();
    await expect.element(page.getByRole("button", { name: "Cancel" })).toHaveFocus();

    await userEvent.click(page.getByText("It is removed for everyone."));
    expect(view.emitted("cancel")).toBeUndefined();
    await userEvent.keyboard("{Escape}");
    expect(view.emitted("cancel")).toHaveLength(1);
    // The backdrop belongs to the dialog element: a point left of its box is outside.
    await userEvent.click(dialog(), { position: { x: -40, y: 20 }, force: true });

    expect(view.emitted("cancel")).toHaveLength(2);
    expect(view.emitted("confirm")).toBeUndefined();
  });

  it("gives the focus back to the trigger when it closes", async () => {
    // The trigger belongs to the owner of the dialog, so the test adds a plain button of its own.
    const trigger = document.body.appendChild(document.createElement("button"));
    trigger.textContent = "Open it";
    trigger.focus();
    const view = await renderOpen();
    await expect.element(page.getByRole("button", { name: "Cancel" })).toHaveFocus();

    await view.rerender({ open: false });

    await expect.element(dialog()).not.toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Open it" })).toHaveFocus();
    trigger.remove();
  });

  it("allows no second confirm and no cancel while the action runs", async () => {
    const view = await renderOpen({ busy: true });

    await userEvent.keyboard("{Escape}");

    await expect.element(page.getByRole("button", { name: "Remove" })).toBeDisabled();
    await expect.element(page.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(view.emitted("cancel")).toBeUndefined();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderOpen();

    expect(await axeViolations()).toEqual([]);
  });
});
