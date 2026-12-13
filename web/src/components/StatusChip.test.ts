import { page } from "vitest/browser";
import { describe, expect, it } from "vitest";
import StatusChip from "./StatusChip.vue";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";

describe("StatusChip", () => {
  it("shows the state as a sentence-case word and keeps the enum in data-state", async () => {
    await renderComponent(StatusChip, { props: { state: "TAKING_OFF", tone: "ok", testid: "chip" } });

    await expect.element(page.getByText("Taking off", { exact: true })).toBeVisible();
    // The enum and the tone exist only as data attributes, so the chip is found by its test id.
    await expect.element(page.getByTestId("chip")).toHaveAttribute("data-state", "TAKING_OFF");
    await expect.element(page.getByTestId("chip")).toHaveAttribute("data-tone", "ok");
  });

  it("shows the word it was given instead of the enum", async () => {
    await renderComponent(StatusChip, { props: { state: "LOST", text: "Link lost", tone: "crit", testid: "chip" } });

    await expect.element(page.getByText("Link lost", { exact: true })).toBeVisible();
    await expect.element(page.getByTestId("chip")).toHaveAttribute("data-state", "LOST");
    await expect.element(page.getByTestId("chip")).toHaveAttribute("title", "LOST");
  });

  it("draws a lost link with a dashed outline, so colour is not the only sign", async () => {
    await renderComponent(StatusChip, { props: { state: "LOST", text: "Link lost", tone: "crit", testid: "chip" } });

    expect(getComputedStyle(page.getByTestId("chip").element()).borderStyle).toBe("dashed");
  });

  it.each(THEMES)("has no accessibility violations in any tone in the %s theme", async (theme) => {
    useTheme(theme);
    for (const tone of ["ok", "warn", "crit", "accent", "neutral"] as const) {
      await renderComponent(StatusChip, { props: { state: tone.toUpperCase(), tone } });
    }

    await renderComponent(StatusChip, { props: { state: "COMPLETED", tone: "ok", icon: "check", testid: "complete" } });
    const chip = page.getByTestId("complete");
    await expect.element(chip).toHaveTextContent("Completed");
    // The check is decorative; the state is also conveyed by the chip text.
    expect(chip.element().querySelector('[data-icon="check"]')?.getAttribute("aria-hidden")).toBe("true");
    expect(await axeViolations()).toEqual([]);
  });
});
