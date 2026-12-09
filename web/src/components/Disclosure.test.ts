import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import Disclosure from "./Disclosure.vue";

const render = (props: Record<string, unknown> = {}) =>
  renderComponent(Disclosure, { props: { label: "Details", ...props }, slots: { default: "<p>Heading 270 degrees</p>" } });
const toggle = (name = "Details") => page.getByRole("button", { name });

describe("Disclosure", () => {
  it("is folded at first and opens and closes with the button", async () => {
    await render();

    await expect.element(toggle()).toHaveAttribute("aria-expanded", "false");
    await expect.element(page.getByText("Heading 270 degrees")).not.toBeVisible();
    await userEvent.click(toggle());
    await expect.element(toggle()).toHaveAttribute("aria-expanded", "true");
    await expect.element(page.getByText("Heading 270 degrees")).toBeVisible();
    await userEvent.click(toggle());

    await expect.element(page.getByText("Heading 270 degrees")).not.toBeVisible();
  });

  it("opens from the keyboard", async () => {
    await render();

    await userEvent.tab();
    await userEvent.keyboard("{Enter}");

    await expect.element(page.getByText("Heading 270 degrees")).toBeVisible();
  });

  it("can start open", async () => {
    await render({ open: true });

    await expect.element(page.getByText("Heading 270 degrees")).toBeVisible();
  });

  it("shows a count after the label", async () => {
    await render({ label: "More filters", count: 2 });

    await expect.element(toggle("More filters (2)")).toBeVisible();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await render({ open: true });

    expect(await axeViolations()).toEqual([]);
  });
});
