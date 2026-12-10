import { page } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations } from "../../tests/axe";
import AppIcon from "./AppIcon.vue";

describe("AppIcon", () => {
  it("is decoration, hidden from screen readers, when it has no label", async () => {
    await renderComponent(AppIcon, { props: { name: "spark" } });

    expect(page.getByRole("img").elements()).toHaveLength(0);
  });

  it("is an image with a name when it has a label", async () => {
    await renderComponent(AppIcon, { props: { name: "info", label: "More about this" } });

    await expect.element(page.getByRole("img", { name: "More about this" })).toBeVisible();
    expect(await axeViolations()).toEqual([]);
  });

  it.each([16, 20])("draws at %s px", async (size) => {
    await renderComponent(AppIcon, { props: { name: "chevron", size, label: "Open" } });

    const box = page.getByRole("img", { name: "Open" }).element().getBoundingClientRect();
    expect([box.width, box.height]).toEqual([size, size]);
  });

  it.each(["spark", "close", "more", "info", "chevron", "send", "pin", "refresh", "plus", "minus", "check", "alert", "crosshair", "layers", "edit", "arrow-left"] as const)(
    "draws the %s icon with at least one shape",
    async (name) => {
      await renderComponent(AppIcon, { props: { name, label: name } });

      const shapes = page.getByRole("img", { name }).element().querySelectorAll("path");
      expect(shapes.length).toBeGreaterThan(0);
    },
  );
});
