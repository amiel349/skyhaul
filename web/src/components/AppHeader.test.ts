import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import type { User } from "../api/types";
import { useConnectionStore } from "../stores/connection";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import AppHeader from "./AppHeader.vue";

// Renders only the header, on the app's router. The chat drawer's state belongs to App, so it is a prop here.
async function renderHeader(role: User["role"] = "dispatcher", props: { chatOpen?: boolean } = {}) {
  const view = await renderComponent(AppHeader, { route: "/drones", user: { role }, props: { chatOpen: false, ...props } });
  return view;
}

/** A visitor or admin whose simulation is running, as the sandbox store knows it. */
async function renderWithSimulation(role: User["role"] = "visitor") {
  fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 5 }));
  const view = await renderHeader(role);
  await useSandboxStore(view.pinia).init();
  return view;
}

const launcher = () => page.getByRole("button", { name: "Ask SkyhaulAI" });

afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow

describe("AppHeader", () => {
  it("shows the brand, the navigation and the connection in one row", async () => {
    await renderHeader();

    await expect.element(page.getByText("Skyhaul")).toBeInTheDocument();
    await expect.element(page.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    await expect.element(page.getByRole("link", { name: "Fleet" })).toHaveAttribute("aria-current", "page");
    await expect.element(page.getByTestId("connection-badge")).toBeInTheDocument();
    expect(page.getByRole("banner").element().getBoundingClientRect().height).toBe(52);
  });

  it("shows the account menu of the signed-in user", async () => {
    await renderHeader();

    await expect.element(page.getByRole("button", { name: "Account menu for a@skyhaul.dev" })).toBeInTheDocument();
  });

  it("shows a visitor the simulation menu, Ask SkyhaulAI and a Demo chip", async () => {
    await renderWithSimulation("visitor");

    await expect.element(page.getByRole("button", { name: "Simulation · Running · 5" })).toBeInTheDocument();
    await expect.element(launcher()).toBeVisible();
    await expect.element(page.getByText("Demo", { exact: true })).toBeVisible();
  });

  it("shows an admin with a simulation the same controls, without the Demo chip", async () => {
    await renderWithSimulation("admin");

    await expect.element(page.getByRole("button", { name: "Simulation · Running · 5" })).toBeInTheDocument();
    await expect.element(launcher()).toBeVisible();
    await expect.element(page.getByText("Demo", { exact: true })).not.toBeInTheDocument();
  });

  it.each(["dispatcher", "viewer"] as const)("shows a %s neither Ask SkyhaulAI nor a simulation", async (role) => {
    await renderHeader(role);

    await expect.element(launcher()).not.toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: /^Simulation/ })).not.toBeInTheDocument();
  });

  it.each(["viewer", "dispatcher", "admin", "visitor"] as const)("offers Send feedback to a %s", async (role) => {
    await renderHeader(role);

    await expect.element(page.getByRole("button", { name: "Send feedback" })).toBeVisible();
  });

  it("asks to toggle the chat when the launcher is pressed, and says whether it is open", async () => {
    const { emitted } = await renderHeader("visitor", { chatOpen: true });

    await expect.element(launcher()).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(launcher());

    expect(emitted()).toHaveProperty("toggleChat");
  });

  it("shows the connection as one chip when the feed breaks", async () => {
    const { pinia } = await renderHeader();

    useConnectionStore(pinia).set("reconnecting");

    await expect.element(page.getByRole("status")).toHaveTextContent("Reconnecting…");
  });

  // Issue 245: with a running simulation and the feed offline, its longest state (nothing is connected in a
  // component test). 1100 px is where the labels drop least, 1280 px where the launcher and feedback show theirs.
  const LINKS = ["Map", "Fleet", "Missions", "Alerts"];
  it.each(
    (["visitor", "viewer", "dispatcher", "admin"] as const).flatMap((role) => [1100, 1280].map((width) => [role, width] as const)),
  )("keeps a %s's header and account menu inside %i px, every link showing", async (role, width) => {
    await page.viewport(width, 800);
    await renderWithSimulation(role);

    for (const name of role === "admin" ? [...LINKS, "Logs", "Feedback"] : LINKS) {
      await expect.element(page.getByRole("link", { name, exact: true })).toBeVisible();
    }
    await expect.element(page.getByTestId("connection-badge")).toHaveTextContent("Offline, data may be stale");
    await expect.element(page.getByRole("button", { name: "Notifications", exact: true })).toBeVisible();
    const header = page.getByRole("banner").element();
    const account = page.getByRole("button", { name: /^Account menu for / }).element();
    expect(header.scrollWidth).toBeLessThanOrEqual(header.clientWidth);
    expect(account.getBoundingClientRect().right).toBeLessThanOrEqual(width);
  });

  it("keeps one 52 px row at 390 px: the links fold, and the launcher keeps its name as an icon of 44 px", async () => {
    await page.viewport(390, 800);
    await renderWithSimulation("visitor");

    await expect.element(page.getByRole("button", { name: "Menu" })).toBeVisible();
    await expect.element(page.getByRole("link", { name: "Map" })).not.toBeInTheDocument();
    await expect.element(launcher()).toBeVisible();
    const box = launcher().element().getBoundingClientRect();
    expect([box.width, box.height]).toEqual([44, 44]);
    expect(page.getByRole("banner").element().getBoundingClientRect().height).toBe(52);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });

  it("drops the launcher's text under 1280 px and shows its name in a tooltip on focus", async () => {
    await page.viewport(1279, 800);
    await renderWithSimulation("visitor");
    expect(launcher().element().getBoundingClientRect().width).toBe(44);

    launcher().element().focus();

    await expect.element(page.getByRole("tooltip")).toHaveTextContent("Ask SkyhaulAI");
  });

  it("shows the launcher's text from 1280 px up", async () => {
    await page.viewport(1280, 800);
    await renderWithSimulation("visitor");

    expect(launcher().element().getBoundingClientRect().width).toBeGreaterThan(100);
    launcher().element().focus();
    await expect.element(page.getByRole("tooltip")).not.toBeInTheDocument(); // hidden by CSS: the label says it
  });

  it("keeps the focus on the launcher when the window crosses 1280 px", async () => {
    await page.viewport(1300, 800);
    await renderWithSimulation("visitor");
    launcher().element().focus();

    await page.viewport(1200, 800);

    await expect.element(launcher()).toHaveFocus();
    expect(launcher().element().getBoundingClientRect().width).toBe(44);
  });

  it.each(["reconnecting", "offline"] as const)("keeps the %s row inside 390 px for a visitor", async (status) => {
    await page.viewport(390, 800);
    const view = await renderWithSimulation("visitor");
    const connection = useConnectionStore(view.pinia);
    connection.touch();
    connection.set(status);
    await expect.element(page.getByTestId("connection-badge")).toHaveAttribute("data-status", status);

    const avatar = page.getByRole("button", { name: /^Account menu for/ }).element().getBoundingClientRect();
    expect(avatar.right).toBeLessThanOrEqual(390);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
  });

  it("has no accessibility violations, wide and narrow, in both themes", async () => {
    await renderWithSimulation("visitor");
    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
    }

    await page.viewport(390, 800);
    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
    }
  });
});
