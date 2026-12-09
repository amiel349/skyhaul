import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import RelTime from "./RelTime.vue";

const NOW = new Date("2026-01-15T12:00:00Z");
const secondsAgo = (seconds: number): string => new Date(NOW.getTime() - seconds * 1000).toISOString();

describe("RelTime", () => {
  it("writes the age in words", async () => {
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setInterval", "clearInterval"] });

    await renderComponent(RelTime, { props: { iso: secondsAgo(4 * 60) } });

    await expect.element(page.getByText("4 min ago")).toBeVisible();
  });

  it("keeps counting on the server clock while it is on screen", async () => {
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setInterval", "clearInterval"] });
    await renderComponent(RelTime, { props: { iso: secondsAgo(2) } });
    await expect.element(page.getByText("just now")).toBeVisible();

    await vi.advanceTimersByTimeAsync(20_000);

    await expect.element(page.getByText("22 s ago")).toBeVisible();
  });

  it("gives the exact time in UTC and local to keyboard and screen reader users", async () => {
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setInterval", "clearInterval"] });
    await renderComponent(RelTime, { props: { iso: "2026-01-15T11:56:00Z" } });

    await userEvent.tab();

    await expect.element(page.getByText(/11:56:00 UTC/)).toBeVisible();
    await expect.element(page.getByText(/UTC · local 2026-01-15/)).toBeVisible();
    await expect.element(page.getByText("4 min ago")).toHaveAccessibleDescription(/2026-01-15 11:56:00 UTC/);
  });

  it("says there is no data, with no tooltip, when it has no time", async () => {
    await renderComponent(RelTime, { props: { iso: null } });

    await expect.element(page.getByText("No data")).toBeVisible();
    await expect.element(page.getByText(/UTC/)).not.toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderComponent(RelTime, { props: { iso: "2026-01-15T11:56:00Z" } });

    expect(await axeViolations()).toEqual([]);
  });
});
