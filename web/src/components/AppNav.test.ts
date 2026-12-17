import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { renderComponent } from "../../tests/render";
import type { User } from "../api/types";
import { useAlertsStore } from "../stores/alerts";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { alertFaketory } from "../../tests/faketories";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import AppNav from "./AppNav.vue";

// Renders only the navigation, on the app's router (no page component is rendered beside it).
const render = (route: string, role: User["role"] = "dispatcher") => renderComponent(AppNav, { route, user: { role }, realtime: true });
const link = (name: string) => page.getByRole("link", { name });
const menuButton = () => page.getByRole("button", { name: "Menu" });

afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow

describe("AppNav", () => {
  it("links the map, the fleet, the missions and the alerts pages, in a navigation landmark", async () => {
    await render("/");

    await expect.element(page.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    await expect.element(link("Map")).toHaveAttribute("href", "/");
    await expect.element(link("Fleet")).toHaveAttribute("href", "/drones");
    await expect.element(link("Missions")).toHaveAttribute("href", "/missions");
    await expect.element(link("Alerts")).toHaveAttribute("href", "/alerts");
  });

  it("marks Missions as the current page on the missions page", async () => {
    await render("/missions");

    await expect.element(link("Missions")).toHaveAttribute("aria-current", "page");
    await expect.element(link("Map")).not.toHaveAttribute("aria-current");
  });

  it("marks the map as the current page on the map page", async () => {
    await render("/");

    await expect.element(link("Map")).toHaveAttribute("aria-current", "page");
    await expect.element(link("Alerts")).not.toHaveAttribute("aria-current");
  });

  it("still marks the map as current while a drone is open on it", async () => {
    await render("/drones/d1");

    await expect.element(link("Map")).toHaveAttribute("aria-current", "page");
  });

  it("marks Alerts as the current page on the alerts page", async () => {
    await render("/alerts");

    await expect.element(link("Alerts")).toHaveAttribute("aria-current", "page");
    await expect.element(link("Map")).not.toHaveAttribute("aria-current");
  });

  it("marks Fleet as the current page on the fleet page", async () => {
    await render("/drones");

    await expect.element(link("Fleet")).toHaveAttribute("aria-current", "page");
    await expect.element(link("Map")).not.toHaveAttribute("aria-current");
    await expect.element(link("Alerts")).not.toHaveAttribute("aria-current");
  });

  it("goes to the alerts page when its link is clicked, for a visitor too", async () => {
    const { router } = await render("/", "visitor");

    await userEvent.click(link("Alerts"));

    await expect.element(link("Alerts")).toHaveAttribute("aria-current", "page");
    expect(router.currentRoute.value.name).toBe("alerts");
  });

  it("can be reached and used from the keyboard", async () => {
    const { router } = await render("/");
    link("Alerts").element().focus();

    await userEvent.keyboard("{Enter}");

    expect(router.currentRoute.value.name).toBe("alerts");
  });

  it.each(["dispatcher", "viewer", "visitor"] as const)("has no Logs or Feedback link for a %s", async (role) => {
    await render("/", role);

    await expect.element(link("Logs")).not.toBeInTheDocument();
    await expect.element(link("Feedback")).not.toBeInTheDocument();
    await expect.element(page.getByRole("link")).toHaveLength(4);
  });

  it("links the logs and the feedback pages for an admin, last", async () => {
    await render("/", "admin");

    await expect.element(link("Logs")).toHaveAttribute("href", "/logs");
    await expect.element(link("Feedback")).toHaveAttribute("href", "/feedback");
    await expect.element(page.getByRole("link").nth(4)).toHaveTextContent("Logs");
    await expect.element(page.getByRole("link").nth(5)).toHaveTextContent("Feedback");
  });

  it("marks Logs as the current page on the logs page", async () => {
    await render("/logs", "admin");

    await expect.element(link("Logs")).toHaveAttribute("aria-current", "page");
    await expect.element(link("Map")).not.toHaveAttribute("aria-current");
  });

  it("shows the number of open alerts on the Alerts link, without changing the link's name", async () => {
    const { pinia } = await render("/");
    fakeDb.alerts.add(alertFaketory.build({ id: "a1" }), alertFaketory.build({ id: "a2" }));

    await useAlertsStore(pinia).refetch();
    fakeSocket.push("alert.updated", alertFaketory.build({ id: "a3", cleared_at: "2026-01-01T00:00:00Z" }));

    await expect.element(page.getByTestId("nav-alerts-count")).toHaveTextContent("2");
    await expect.element(link("Alerts")).toHaveAccessibleDescription("2 open alerts");
  });

  it("shows no count, not a zero, until the open alerts have been read", async () => {
    await render("/missions");

    fakeSocket.push("alert.updated", alertFaketory.build({ id: "a1" })); // a socket event on a page that never loaded them

    await expect.element(page.getByTestId("nav-alerts-count")).not.toBeInTheDocument();
  });

  it("shows no count when no alert is open", async () => {
    await render("/");

    await expect.element(page.getByTestId("nav-alerts-count")).not.toBeInTheDocument();
  });

  it("folds into a Menu button under 1000 px, which opens the links", async () => {
    await page.viewport(800, 800);
    await render("/missions");
    await expect.element(link("Alerts")).not.toBeInTheDocument();
    await expect.element(menuButton()).toHaveAttribute("aria-expanded", "false");

    await userEvent.click(menuButton());

    await expect.element(menuButton()).toHaveAttribute("aria-expanded", "true");
    await expect.element(page.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    await expect.element(link("Missions")).toHaveAttribute("aria-current", "page");
  });

  it("goes to a page from the folded menu and closes it", async () => {
    await page.viewport(800, 800);
    const { router } = await render("/");
    await userEvent.click(menuButton());

    await userEvent.click(link("Alerts"));

    expect(router.currentRoute.value.name).toBe("alerts");
    await expect.element(link("Alerts")).not.toBeInTheDocument();
  });

  it("closes the folded menu with Escape and returns the focus to the Menu button", async () => {
    await page.viewport(800, 800);
    await render("/");
    await userEvent.click(menuButton());
    await expect.element(link("Map")).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");

    await expect.element(link("Map")).not.toBeInTheDocument();
    await expect.element(menuButton()).toHaveFocus();
  });

  it("has no Menu button from 1000 px up", async () => {
    await page.viewport(1000, 800);
    await render("/");

    await expect.element(menuButton()).not.toBeInTheDocument();
    await expect.element(link("Map")).toBeVisible();
  });

  it("has no accessibility violations, wide and folded, in both themes", async () => {
    const { pinia } = await render("/");
    fakeDb.alerts.add(alertFaketory.build({ id: "a1" }));
    await useAlertsStore(pinia).refetch();

    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
    }
    await page.viewport(800, 800);
    await userEvent.click(menuButton());
    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
    }
  });
});
