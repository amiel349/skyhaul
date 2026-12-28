import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import AppButton from "./AppButton.vue";

const render = (props: Record<string, unknown> = {}, slots: Record<string, string> = {}) =>
  renderComponent(AppButton, { props, slots: { default: "Save", ...slots } });
const button = () => page.getByRole("button", { name: "Save" });

describe("AppButton", () => {
  it.each(["primary", "secondary", "ghost", "danger"])("renders the %s variant with its text", async (variant) => {
    await render({ variant, size: "sm" });

    await expect.element(button()).toBeVisible();
    await expect.element(button()).toHaveAttribute("type", "button");
  });

  it.each([
    ["sm", 28],
    ["md", 32],
  ])("is %s: %s px tall", async (size, height) => {
    await render({ size });

    expect((button().element() as HTMLElement).getBoundingClientRect().height).toBe(height);
  });

  it("is a real link drawn like a button when it has a route", async () => {
    const { router } = await renderComponent(AppButton, {
      route: "/missions",
      props: { variant: "primary", to: { name: "fleet", query: { plan: "new" } } },
      slots: { default: "New mission" },
      user: { role: "dispatcher" },
    });
    const link = page.getByRole("link", { name: "New mission" });

    await expect.element(link).toHaveAttribute("href", "/?plan=new");
    expect((link.element() as HTMLElement).getBoundingClientRect().height).toBe(32);
    await expect.element(link).toHaveStyle({ textDecorationLine: "none" });
    await userEvent.click(link);
    await expect.poll(() => router.currentRoute.value.name).toBe("fleet");
  });

  it("fires click when pressed with the mouse or the keyboard", async () => {
    const onClick = vi.fn();
    await render({ onClick });

    await userEvent.click(button());
    (button().element() as HTMLElement).focus();
    await userEvent.keyboard("{Enter}");

    expect(onClick).toHaveBeenCalledTimes(2);
  });

  it("keeps its text and fires no click while loading", async () => {
    const onClick = vi.fn();
    await render({ loading: true, onClick });

    await expect.element(button()).toBeDisabled();
    await expect.element(button()).toHaveAttribute("aria-busy", "true");
    await userEvent.click(button(), { force: true });

    expect(onClick).not.toHaveBeenCalled();
  });

  it("fires no click when disabled", async () => {
    const onClick = vi.fn();
    await render({ disabled: true, onClick });

    await expect.element(button()).toBeDisabled();
    await userEvent.click(button(), { force: true });

    expect(onClick).not.toHaveBeenCalled();
  });

  it("stays focusable and says why when it is disabled with a reason", async () => {
    const onClick = vi.fn();
    await render({ disabled: true, reason: "Select a drone first", onClick });

    await userEvent.tab();
    await userEvent.keyboard("{Enter}");

    await expect.element(button()).toHaveFocus();
    await expect.element(button()).toHaveAttribute("aria-disabled", "true");
    await expect.element(button()).toHaveAccessibleDescription("Select a drone first");
    await expect.element(page.getByText("Select a drone first")).toBeVisible();
    expect(onClick).not.toHaveBeenCalled();
  });

  it("shows an icon next to its text without adding to its name", async () => {
    await render({}, { icon: "<svg data-testid='glyph' width='16' height='16'></svg>" });

    await expect.element(page.getByTestId("glyph")).toBeVisible();
    await expect.element(button()).toBeVisible();
  });

  it.each(THEMES)("keeps the reason readable, with enough contrast, in the %s theme", async (theme) => {
    useTheme(theme);
    await renderComponent(AppButton, { props: { variant: "primary", disabled: true, reason: "Select a drone first" }, slots: { default: "Send" } });
    await renderComponent(AppButton, { props: { variant: "secondary", disabled: true, reason: "Nothing to cancel" }, slots: { default: "Cancel" } });
    await userEvent.tab();
    await userEvent.tab();

    await expect.element(page.getByText("Select a drone first")).not.toBeVisible();
    await expect.element(page.getByText("Nothing to cancel")).toBeVisible();
    expect(getComputedStyle(page.getByText("Nothing to cancel").element()).opacity).toBe("1");
    expect(await axeViolations()).toEqual([]);
  });

  it.each(THEMES)("keeps a solid danger label at full strength when it is disabled, in the %s theme", async (theme) => {
    useTheme(theme);
    await render({ variant: "danger", solid: true, disabled: true });
    const probe = document.body.appendChild(document.createElement("span"));
    probe.style.backgroundColor = "var(--crit)";
    const critical = getComputedStyle(probe).backgroundColor;
    probe.remove();
    const face = button().element();
    expect(getComputedStyle(face).backgroundColor).toBe(critical);
    expect(getComputedStyle(face.querySelector(".content") as Element).opacity).toBe("1");
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderComponent(AppButton, { props: { variant: "primary" }, slots: { default: "Save" } });
    await renderComponent(AppButton, { props: { variant: "secondary" }, slots: { default: "Cancel" } });
    await renderComponent(AppButton, { props: { variant: "ghost" }, slots: { default: "Later" } });
    await renderComponent(AppButton, { props: { variant: "danger" }, slots: { default: "Remove" } });
    await renderComponent(AppButton, { props: { variant: "danger", solid: true }, slots: { default: "Delete" } });
    await renderComponent(AppButton, { props: { variant: "danger", solid: true, disabled: true }, slots: { default: "Remove" } });

    expect(await axeViolations()).toEqual([]);
  });
});
