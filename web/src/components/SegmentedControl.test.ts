import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { renderComponent } from "../../tests/render";
import SegmentedControl from "./SegmentedControl.vue";

const options = [
  { value: "drone", label: "Drone" },
  { value: "missions", label: "Missions" },
];
const render = (modelValue = "drone") =>
  renderComponent(SegmentedControl, { props: { modelValue, options, label: "Side panel" } });

describe("SegmentedControl", () => {
  it("is a named group of toggle buttons with the chosen one pressed", async () => {
    await render("missions");

    const group = page.getByRole("group", { name: "Side panel" });
    await expect.element(group.getByRole("button", { name: "Missions" })).toHaveAttribute("aria-pressed", "true");
    await expect.element(group.getByRole("button", { name: "Drone" })).toHaveAttribute("aria-pressed", "false");
  });

  it("emits the chosen value on a click and on Enter", async () => {
    const view = await render();

    await userEvent.click(page.getByRole("button", { name: "Missions" }));
    page.getByRole("button", { name: "Drone" }).element().focus();
    await userEvent.keyboard("{Enter}");

    expect(view.emitted("update:modelValue")).toEqual([["missions"], ["drone"]]);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await render();

    expect(await axeViolations()).toEqual([]);
  });
});
