import { page } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { renderComponent } from "../../tests/render";
import AppHeader from "./AppHeader.vue";

// Renders only the header, on the app's router, signed in as a dispatcher.
const render = (slots?: Record<string, string>) =>
  renderComponent(AppHeader, { route: "/drones", user: { role: "dispatcher" }, slots });

describe("AppHeader", () => {
  it("shows the brand", async () => {
    await render();

    await expect.element(page.getByText("Skyhaul")).toBeInTheDocument();
  });

  it("shows the navigation to the pages, marking the current one", async () => {
    await render();

    await expect.element(page.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    await expect.element(page.getByRole("link", { name: "Fleet" })).toHaveAttribute("aria-current", "page");
  });

  it("shows the connection status", async () => {
    await render();

    await expect.element(page.getByTestId("connection-badge")).toBeInTheDocument();
  });

  it("shows the account menu of the signed-in user", async () => {
    await render();

    await expect.element(page.getByRole("button", { name: "Account menu for a@skyhaul.dev" })).toBeInTheDocument();
  });

  it("shows what a page puts in its slot", async () => {
    await render({ default: "<button>Page controls</button>" });

    await expect.element(page.getByRole("button", { name: "Page controls" })).toBeInTheDocument();
  });

  it("shows no page controls when the page puts nothing in the slot", async () => {
    await render();

    await expect.element(page.getByRole("button", { name: "Page controls" })).not.toBeInTheDocument();
  });
});
