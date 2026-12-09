import { page } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import EmptyState from "./EmptyState.vue";

describe("EmptyState", () => {
  it("says what is missing in one line", async () => {
    await renderComponent(EmptyState, { props: { text: "No drones yet" } });

    await expect.element(page.getByText("No drones yet")).toBeVisible();
  });

  it("shows the action that fixes it when there is one", async () => {
    await renderComponent(EmptyState, {
      props: { text: "No drones yet" },
      slots: { default: "<button type='button'>New simulation</button>" },
    });

    await expect.element(page.getByRole("button", { name: "New simulation" })).toBeVisible();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderComponent(EmptyState, { props: { text: "No drones yet", icon: "pin" } });

    expect(await axeViolations()).toEqual([]);
  });
});
