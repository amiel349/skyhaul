import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { useAuthStore } from "../stores/auth";
import { THEME_KEY, useThemeStore } from "../theme/theme";
import UserMenu from "./UserMenu.vue";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { userFaketory } from "../../tests/faketories";

// The socket module is the one thing the auth store's logout reaches outside the page.
vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

// Renders only UserMenu, for a signed-in user, with the theme store started on a dark page.
async function renderMenu() {
  document.documentElement.setAttribute("data-theme", "dark");
  fakeDb.sessions.start(userFaketory.build()); // the refresh cookie a signed-in browser holds
  const { pinia } = await renderComponent(UserMenu, { user: { role: "admin" } });
  useThemeStore(pinia).init();
  return { auth: useAuthStore(pinia) };
}

const avatar = () => page.getByRole("button", { name: "Account menu for a@skyhaul.dev" });
const menu = () => page.getByRole("menu", { name: "Account" });
const themeToggle = () => page.getByRole("menuitemcheckbox", { name: "Dark mode" });

describe("UserMenu", () => {
  it("shows the initials in the avatar and the login and role in the menu", async () => {
    await renderMenu();
    await expect.element(avatar()).toHaveAttribute("data-initials", "A"); // drawn by CSS, so not text

    await userEvent.click(avatar());

    await expect.element(avatar()).toHaveAttribute("aria-expanded", "true");
    await expect.element(menu().getByText("a@skyhaul.dev", { exact: true })).toBeInTheDocument();
    await expect.element(menu().getByText("Admin", { exact: true })).toBeInTheDocument();
  });

  it("closes with Escape and puts the focus back on the avatar", async () => {
    await renderMenu();
    await userEvent.click(avatar());
    await expect.element(menu()).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");

    await expect.element(menu()).not.toBeInTheDocument();
    await expect.element(avatar()).toHaveFocus();
  });

  it("closes on a click outside", async () => {
    await renderMenu();
    const outside = document.createElement("button");
    outside.textContent = "Outside";
    document.body.append(outside);
    await userEvent.click(avatar());
    await expect.element(menu()).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: "Outside" }));
    outside.remove();

    await expect.element(menu()).not.toBeInTheDocument();
  });

  it("switches the theme at once with the toggle and remembers only its name", async () => {
    await renderMenu();
    await userEvent.click(avatar());
    await expect.element(themeToggle()).toHaveAttribute("aria-checked", "true");

    await userEvent.click(themeToggle());

    await expect.element(themeToggle()).toHaveAttribute("aria-checked", "false");
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    expect(localStorage.getItem(THEME_KEY)).toBe("light");
  });

  it("signs out from the menu: the server is told, the session is cleared and the menu closes", async () => {
    const { auth } = await renderMenu();
    await userEvent.click(avatar());

    await userEvent.click(page.getByRole("menuitem", { name: "Sign out" }));

    await expect.poll(() => auth.token).toBeNull();
    expect(fakeDb.sessions.logoutRequests).toHaveLength(1);
    await expect.element(menu()).not.toBeInTheDocument();
  });

  it("keeps the bar to the avatar for staff: identity is in the menu, with no admin entry", async () => {
    await renderMenu();

    await expect.element(page.getByText("a@skyhaul.dev", { exact: true })).not.toBeInTheDocument();
    await expect.element(page.getByText("Demo", { exact: true })).not.toBeInTheDocument();
    await userEvent.click(avatar());
    await expect.element(page.getByRole("menuitem", { name: /admin|users|audit|staff/i })).not.toBeInTheDocument();
  });

  it("shows a Demo chip in the bar for a visitor, who is called a demo visitor in the menu", async () => {
    fakeDb.sessions.start(userFaketory.build({ role: "visitor" }));
    await renderComponent(UserMenu, { user: { role: "visitor", email: "visitor-1@visitor.invalid" } });

    await expect.element(page.getByText("Demo", { exact: true })).toBeVisible();
    await userEvent.click(page.getByRole("button", { name: "Account menu for Demo visitor" }));
    await expect.element(menu().getByText("Demo visitor", { exact: true })).toBeVisible();
  });

  it("opens with the arrow keys, moves between the items and closes with Escape", async () => {
    await renderMenu();
    avatar().element().focus();

    await userEvent.keyboard("{Enter}");
    await expect.element(themeToggle()).toHaveFocus();
    await userEvent.keyboard("{ArrowDown}");
    await expect.element(page.getByRole("menuitem", { name: "Sign out" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");

    await expect.element(avatar()).toHaveFocus();
  });

  it("has no accessibility violations, open or closed, in both themes", async () => {
    fakeDb.sessions.start(userFaketory.build({ role: "visitor" }));
    await renderComponent(UserMenu, { route: "/", user: { role: "visitor" } });

    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
      await userEvent.click(page.getByRole("button", { name: /^Account menu for/ }));
      expect(await axeViolations()).toEqual([]);
      await userEvent.keyboard("{Escape}");
    }
  });

  it("leads a visitor to the staff sign-in page", async () => {
    fakeDb.sessions.start(userFaketory.build({ role: "visitor" }));
    const { router } = await renderComponent(UserMenu, {
      route: "/",
      user: { role: "visitor", email: "visitor-1@visitor.invalid" },
    });
    await userEvent.click(page.getByRole("button", { name: "Account menu for Demo visitor" }));
    await expect.element(page.getByText(/visitor\.invalid/)).not.toBeInTheDocument();

    await userEvent.click(page.getByRole("menuitem", { name: "Staff sign in" }));

    await expect.poll(() => router.currentRoute.value.name).toBe("login");
  });
});
