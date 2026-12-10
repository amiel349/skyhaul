import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { renderComponent } from "../../tests/render";
import DemoLimitView from "./DemoLimitView.vue";

afterEach(() => page.viewport(1280, 800));

describe("DemoLimitView", () => {
  it("says the daily limit is reached and leads staff to the sign-in page", async () => {
    const { router } = await renderComponent(DemoLimitView, { route: "/demo-limit" });
    await expect.element(page.getByRole("heading", { name: "Daily demo limit reached" })).toBeInTheDocument();

    await userEvent.click(page.getByRole("link", { name: "Staff sign in" }));

    await expect.poll(() => router.currentRoute.value.name).toBe("login");
  });

  it.each([390, 1100])("keeps the card inside the page at %i px", async (width) => {
    await page.viewport(width, 800);
    await renderComponent(DemoLimitView, { route: "/demo-limit" });

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderComponent(DemoLimitView, { route: "/demo-limit" });

    expect(await axeViolations()).toEqual([]);
  });
});
