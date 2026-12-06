import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { useAuthStore } from "../stores/auth";
import { THEME_KEY, useThemeStore } from "../theme/theme";
import UserMenu from "./UserMenu.vue";
import { renderComponent } from "../../tests/render";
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

/** Left edge of the glyphs, so leading whitespace in the template does not count. */
function inkLeft(root: Element, label: string): number {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent ?? "";
    const at = text.indexOf(label);
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + label.length);
    return range.getBoundingClientRect().left;
  }
  throw new Error(`no ink for ${label}`);
}

describe("UserMenu", () => {
  it("shows the initials in the avatar and the login and role in the menu", async () => {
    await renderMenu();
    await expect.element(avatar()).toHaveTextContent("A");

    await userEvent.click(avatar());

    await expect.element(avatar()).toHaveAttribute("aria-expanded", "true");
    await expect.element(menu().getByText("a@skyhaul.dev", { exact: true })).toBeInTheDocument();
    await expect.element(menu().getByText("admin", { exact: true })).toBeInTheDocument();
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

  it("lines Log out up with Dark mode", async () => {
    await renderMenu();
    await userEvent.click(avatar());

    const menuEl = menu().element();
    expect(inkLeft(menuEl, "Log out")).toBeCloseTo(inkLeft(menuEl, "Dark mode"), 0);
  });

  it("logs out from the menu: the server is told, the session is cleared and the menu closes", async () => {
    const { auth } = await renderMenu();
    await userEvent.click(avatar());

    await userEvent.click(page.getByRole("menuitem", { name: "Log out" }));

    await expect.poll(() => auth.token).toBeNull();
    expect(fakeDb.sessions.logoutRequests).toHaveLength(1);
    await expect.element(menu()).not.toBeInTheDocument();
  });

  it("shows the email and role beside the avatar, with no admin entry in the menu", async () => {
    await renderMenu();

    await expect.element(page.getByText("a@skyhaul.dev", { exact: true })).toBeVisible();
    await expect.element(page.getByText("admin", { exact: true })).toBeVisible();
    await userEvent.click(avatar());
    await expect.element(page.getByRole("menuitem", { name: /admin|users|audit|staff/i })).not.toBeInTheDocument();
  });

  it("calls a visitor a demo visitor and leads to the staff sign-in page", async () => {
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
