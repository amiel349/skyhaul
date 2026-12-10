import { page } from "vitest/browser";
import { describe, expect, it } from "vitest";
import BatteryBar from "./BatteryBar.vue";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";

describe("BatteryBar", () => {
  it("shows the percentage", async () => {
    await renderComponent(BatteryBar, { props: { pct: 64, testid: "battery" } });

    await expect.element(page.getByText("64%", { exact: true })).toBeInTheDocument();
    // data-low and data-critical exist only as data attributes, so the wrapper is found by its test id.
    await expect.element(page.getByTestId("battery")).toHaveAttribute("data-low", "false");
  });

  it("says LOW in words under 20%", async () => {
    await renderComponent(BatteryBar, { props: { pct: 12, testid: "battery" } });

    await expect.element(page.getByText("LOW 12%", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByTestId("battery")).toHaveAttribute("data-low", "true");
  });

  it("says CRITICAL in words under 10%", async () => {
    await renderComponent(BatteryBar, { props: { pct: 5, testid: "battery" } });

    await expect.element(page.getByText("CRITICAL 5%", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByTestId("battery")).toHaveAttribute("data-critical", "true");
  });

  it("says No data without a value", async () => {
    await renderComponent(BatteryBar, { props: { pct: null, testid: "battery" } });

    await expect.element(page.getByText("No data", { exact: true })).toBeInTheDocument();
  });

  it("shows the minutes of flight left after the percentage", async () => {
    await renderComponent(BatteryBar, { props: { pct: 64, remainingS: 12 * 60 } });

    await expect.element(page.getByText("12 min left", { exact: true })).toBeVisible();
  });

  it("says under 1 min left when less than a minute remains", async () => {
    await renderComponent(BatteryBar, { props: { pct: 3, remainingS: 40 } });

    await expect.element(page.getByText("under 1 min left", { exact: true })).toBeVisible();
  });

  it("shows no minutes without an estimate or without a level", async () => {
    await renderComponent(BatteryBar, { props: { pct: 64, remainingS: null } });
    await expect.element(page.getByText(/min left/)).not.toBeInTheDocument();
  });

  it("dims the bar of a drone whose link is lost and keeps the level in words", async () => {
    await renderComponent(BatteryBar, { props: { pct: 64, dimmed: true, testid: "battery" } });

    const bar = page.getByTestId("battery").element().querySelector(".bar");
    expect(getComputedStyle(bar as Element).opacity).toBe("0.5");
    await expect.element(page.getByText("64%", { exact: true })).toBeVisible();
  });

  it("does not dim the bar of a drone with a working link", async () => {
    await renderComponent(BatteryBar, { props: { pct: 64, testid: "battery" } });

    const bar = page.getByTestId("battery").element().querySelector(".bar");
    expect(getComputedStyle(bar as Element).opacity).toBe("1");
  });

  it("marks the minutes left as the last known ones", async () => {
    await renderComponent(BatteryBar, { props: { pct: 64, remainingS: 600, lastKnown: true } });

    await expect.element(page.getByText("10 min left, last known", { exact: true })).toBeVisible();
  });

  it.each(THEMES)("has no accessibility violations, low, dimmed and with minutes left, in the %s theme", async (theme) => {
    useTheme(theme);
    await renderComponent(BatteryBar, { props: { pct: 12, remainingS: 300, dimmed: true, lastKnown: true } });
    await expect.element(page.getByText("LOW 12%")).toBeVisible();

    expect(await axeViolations()).toEqual([]);
  });
});
