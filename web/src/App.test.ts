import { page, userEvent } from "vitest/browser";
import { describe, expect, it, onTestFinished } from "vitest";
import App from "./App.vue";
import { useAuthStore } from "./stores/auth";
import { fake, fakeSocket } from "../tests/fake-socket";
import { THEMES } from "../tests/axe";
import { useThemeStore } from "./theme/theme";
import { renderComponent } from "../tests/render";
import { fakeDb } from "../tests/fake-db";
import { alertFaketory, commandFaketory, droneFaketory, liveStateFaketory, missionFaketory, sandboxFaketory, userFaketory } from "../tests/faketories";
import type { Command, User } from "./api/types";

// Renders App on the app's router, so the pages are the real login and fleet pages.
async function renderApp(route: string, signedIn: boolean | User["role"] = false) {
  const role = signedIn === true ? "dispatcher" : signedIn;
  const { pinia, router } = await renderComponent(App, {
    route,
    user: role ? { role } : undefined,
  });
  return { pinia, router };
}

const launcher = () => page.getByRole("button", { name: "Ask SkyhaulAI" });
const drawer = () => page.getByRole("dialog", { name: "Ask SkyhaulAI" });
const chatLog = () => page.getByRole("log", { name: "Chat messages" });
const NEXT_NS = sandboxFaketory.namespace(1);

/** A visitor with a running simulation on `route`, with a message already sent in the chat. */
async function renderWithConversation(route: string) {
  fakeDb.sandbox.enable(sandboxFaketory.build());
  const view = await renderApp(route, "visitor");
  await expect.element(page.getByRole("button", { name: /^Simulation · Running/ })).toBeInTheDocument();
  await userEvent.click(launcher());
  await userEvent.fill(page.getByRole("textbox", { name: "Message" }), "Where is drone 1?");
  await userEvent.click(page.getByRole("button", { name: "Send", exact: true }));
  await expect.element(chatLog()).toMatchTextContent("Where is drone 1?");
  return view;
}

describe("App", () => {
  it("renders the page of the current route inside the app shell", async () => {
    await renderApp("/login");

    // The shell is a plain wrapper with no role or text, so it is found by its test id.
    await expect.element(page.getByTestId("app-shell")).toBeInTheDocument();
    await expect.element(page.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    await expect.element(page.getByRole("banner")).not.toBeInTheDocument(); // no header before sign-in
  });

  it("leaves a protected page for the login page when the token is gone", async () => {
    const { pinia, router } = await renderApp("/", true);
    await expect.element(page.getByRole("list")).toBeInTheDocument();

    useAuthStore(pinia).token = null;

    await expect.poll(() => router.currentRoute.value.name).toBe("login");
    await expect.element(page.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
  });

  it("restores the session on a reload from the refresh cookie, without the login page", async () => {
    fakeDb.sessions.start(userFaketory.build());

    const { pinia, router } = await renderApp("/");

    await expect.element(page.getByRole("list")).toBeInTheDocument();
    expect(router.currentRoute.value.name).toBe("fleet");
    expect(useAuthStore(pinia).token).toBe("tok-2");
  });

  it("shows the login page on a reload when there is no valid cookie", async () => {
    const { router } = await renderApp("/");

    await expect.element(page.getByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(router.currentRoute.value.name).toBe("login");
  });

  it("opens the socket once per page and closes the one it leaves, on a Map, Alerts, Map round trip", async () => {
    await renderApp("/", true);
    await expect.poll(() => fake.opened).toBe(1);

    await userEvent.click(page.getByRole("link", { name: "Alerts" }));
    await expect.element(page.getByRole("heading", { name: "Alerts", level: 1 })).toBeInTheDocument();
    await userEvent.click(page.getByRole("link", { name: "Map" }));
    await expect.element(page.getByRole("list").first()).toBeInTheDocument();

    expect(fake.opened).toBe(3);
    expect(fake.closed).toBe(2);
    expect(fake.open).toBe(true);
  });

  it.each(THEMES.flatMap((theme) => [390, 1100, 1440].map((width) => ({ theme, width }))))(
    "restores the selected drone’s home and active Go to from its URL at $width px in the $theme theme",
    async ({ theme, width }) => {
      const target = { lat: 32.065, lon: 34.81 };
      fakeDb.drones.add(droneFaketory.build({
        id: "d1", name: "Alpha", home: { lat: 32.05, lon: 34.8 },
        state: liveStateFaketory.build({ flight_state: "FLYING", target }),
      }));
      fakeDb.commands.add(commandFaketory.build({
        drone_id: "d1", type: "GOTO", status: "ACKED", payload: target as unknown as Command["payload"],
      }));
      onTestFinished(() => page.viewport(1280, 800));
      await page.viewport(width, 800);

      const first = await renderComponent(App, { route: "/", user: { role: "dispatcher" } });
      (await page.getByRole("button", { name: /^Alpha/ }).findElement()).focus();
      await userEvent.keyboard("{Enter}");
      await expect.poll(() => first.router.currentRoute.value.fullPath).toBe("/drones/d1");
      await first.unmount();

      // A fresh app and Pinia from the same URL. Only mocked server data survives.
      const { pinia } = await renderApp("/drones/d1", true);
      useThemeStore(pinia).set(theme);

      const map = page.getByRole("region", { name: "Fleet map" });
      const home = map.getByRole("button", { name: /^Home · Alpha(?:,|$)/ });
      const destination = map.getByRole("button", { name: /^Go to · Alpha(?:,|$)/ });
      await expect.element(home).toBeVisible();
      await expect.element(destination).toBeVisible();
      const frame = map.element().getBoundingClientRect();
      for (const overlay of [home, destination]) {
        const box = overlay.element().getBoundingClientRect();
        expect(box.left).toBeGreaterThan(frame.left);
        expect(box.right).toBeLessThan(frame.right);
        expect(box.top).toBeGreaterThan(frame.top);
        expect(box.bottom).toBeLessThan(frame.bottom);
      }
    },
  );

  it("restores the map viewport, selected aircraft and its mission draft after visiting Alerts", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
    await renderApp("/drones/d1", true);
    const map = page.getByRole("region", { name: "Fleet map" });
    await userEvent.click(page.getByRole("button", { name: "Zoom in" }));
    const viewport = ["data-center-lat", "data-center-lon", "data-zoom"].map(
      (attr) => [attr, map.element().getAttribute(attr)] as const,
    );
    await userEvent.click(page.getByRole("button", { name: "Missions", exact: true }));
    await userEvent.click(page.getByRole("button", { name: "Add waypoint" }));
    await userEvent.fill(page.getByRole("textbox", { name: "Latitude" }), "32.02");
    await userEvent.fill(page.getByRole("textbox", { name: "Name (optional)" }), "Delivery draft");

    await userEvent.click(page.getByRole("link", { name: "Alerts" }));
    await expect.element(page.getByRole("link", { name: "Map" })).toHaveAttribute("href", "/drones/d1");
    await userEvent.click(page.getByRole("link", { name: "Map" }));

    await expect.element(page.getByText("For Alpha", { exact: true })).toBeVisible();
    await expect.element(page.getByRole("textbox", { name: "Name (optional)" })).toHaveValue("Delivery draft");
    await expect.element(page.getByRole("textbox", { name: "Latitude" })).toHaveValue("32.02");
    for (const [attr, value] of viewport) await expect.element(map).toHaveAttribute(attr, value ?? "");
    expect(fakeDb.missions.requests).toHaveLength(0);
  });

  it("opens a mission title on its owner's map and dismisses the detail without deleting history", async () => {
    fakeDb.drones.add(droneFaketory.build({ id: "d1" }), droneFaketory.build({ id: "d2", name: "Bravo" }));
    fakeDb.missions.add(missionFaketory.build({ drone_id: "d2", name: "Harbor run", state: "ABORTED" }));
    const { router } = await renderApp("/drones/d1", true);

    await userEvent.click(page.getByRole("link", { name: "Missions" }));
    await userEvent.click(page.getByRole("link", { name: "Harbor run" }));

    await expect.poll(() => router.currentRoute.value.fullPath).toBe("/drones/d2");
    await expect.element(page.getByRole("heading", { name: "Harbor run" })).toBeVisible();
    await userEvent.click(page.getByRole("button", { name: "Dismiss details" }));

    await expect.element(page.getByRole("heading", { name: "Harbor run" })).not.toBeInTheDocument();
    expect(fakeDb.missions.requests).toHaveLength(0);
    await userEvent.click(page.getByRole("link", { name: "Missions" }));
    await expect.element(page.getByRole("link", { name: "Harbor run" })).toBeVisible();
  });

  it("opens the planner from New mission on a phone, scrolled into view, with the drone picker focused", async () => {
    onTestFinished(() => page.viewport(1280, 800));
    await page.viewport(390, 844);
    fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }), droneFaketory.build({ id: "d2", name: "Bravo" }));
    await renderApp("/missions", true);

    await userEvent.click(page.getByRole("link", { name: "New mission" }));

    const picker = page.getByRole("combobox", { name: "Plan for" });
    await expect.element(picker).toHaveFocus();
    await expect.element(picker).toBeInViewport();
  });

  it("clears completed onboarding from the header and replays it from Simulation", async () => {
    const run = sandboxFaketory.build();
    const aircraft = run.drone_ids[0]!;
    fakeDb.sandbox.enable(run);
    await renderApp("/", "visitor");
    const checklist = page.getByRole("button", { name: /^Try this/ });
    await expect.element(checklist).toHaveAccessibleName("Try this 0/4");
    await userEvent.click(checklist);
    fakeSocket.push("command.updated", commandFaketory.build({ id: "return", drone_id: aircraft, type: "RETURN_HOME", status: "ACKED" }));
    fakeSocket.push("command.updated", commandFaketory.build({ id: "goto", drone_id: aircraft, type: "GOTO", status: "ACKED" }));
    fakeSocket.push("alert.updated", alertFaketory.build({
      drone_id: aircraft, code: "LINK_LOST", acknowledged_at: "2026-01-01T00:10:00Z", acknowledged_by: userFaketory.build().id,
    }));

    await expect.element(checklist).not.toBeInTheDocument();
    const simulation = page.getByRole("button", { name: /^Simulation · Running/ });
    await expect.element(page.getByRole("button", { name: "Close the completed checklist" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    await expect.element(simulation).toHaveFocus();
    await userEvent.click(page.getByRole("link", { name: "Alerts" }));
    await userEvent.click(page.getByRole("button", { name: /^Simulation · Running/ }));
    await userEvent.click(page.getByRole("button", { name: "Replay checklist" }));

    await expect.element(checklist).toHaveAccessibleName("Try this 0/4");
    await expect.element(page.getByRole("region", { name: "Try this" })).toBeVisible();
    fakeSocket.push("command.updated", commandFaketory.build({
      id: "return-new", drone_id: aircraft, type: "RETURN_HOME", status: "ACKED",
      replied_at: new Date(Date.now() + 1000).toISOString(),
    }));
    await expect.element(checklist).toHaveAccessibleName("Try this 1/4");
    expect(fakeDb.sandbox.starts).toHaveLength(0);
  });

  it("shows the header on every signed-in page", async () => {
    await renderApp("/missions", true);
    await expect.element(page.getByRole("banner")).toBeInTheDocument();

    for (const name of ["Alerts", "Fleet", "Map"]) {
      await userEvent.click(page.getByRole("link", { name }));
      await expect.element(page.getByRole("link", { name }).first()).toHaveAttribute("aria-current", "page");
      await expect.element(page.getByRole("banner")).toBeInTheDocument();
    }
  });

  it.each(["/", "/drones", "/missions", "/alerts"])("shows a visitor the simulation menu and Ask SkyhaulAI on %s", async (route) => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ drone_count: 5 }));

    await renderApp(route, "visitor");

    await expect.element(page.getByRole("button", { name: "Simulation · Running · 5" })).toBeInTheDocument();
    await expect.element(launcher()).toBeInTheDocument();
  });

  it("shows the idle warning as a bar under the header, on any page", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ idle_expires_at: new Date(Date.now() + 90_000).toISOString() }));

    await renderApp("/alerts", "visitor");

    await expect.element(page.getByRole("region", { name: "Idle warning" })).toMatchTextContent("for inactivity");
    await expect.element(page.getByRole("button", { name: "Keep going" })).toBeInTheDocument();
  });

  it("keeps Keep going above the open chat drawer", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build({ idle_expires_at: new Date(Date.now() + 90_000).toISOString() }));
    await renderApp("/alerts", "visitor");
    await userEvent.click(launcher());

    const banner = page.getByRole("region", { name: "Idle warning" });
    const keep = page.getByRole("button", { name: "Keep going" });
    await expect.element(banner).toBeVisible();
    await expect.element(drawer()).toBeVisible();
    const bannerBox = banner.element().getBoundingClientRect();
    const drawerBox = drawer().element().getBoundingClientRect();
    expect(drawerBox.top).toBeGreaterThanOrEqual(bannerBox.bottom - 1);
    const keepBox = keep.element().getBoundingClientRect();
    const hit = document.elementFromPoint(keepBox.left + keepBox.width / 2, keepBox.top + keepBox.height / 2);
    expect(keep.element().contains(hit)).toBe(true);
  });

  it("keeps the conversation when the dispatcher leaves the Map page and comes back", async () => {
    await renderWithConversation("/");
    await userEvent.click(launcher());

    await userEvent.click(page.getByRole("link", { name: "Alerts" }));
    await expect.element(page.getByRole("heading", { name: "Alerts", level: 1 })).toBeInTheDocument();
    await userEvent.click(launcher());

    await expect.element(chatLog()).toMatchTextContent("Where is drone 1?");
  });

  it("clears the conversation when the simulation changes on a page that is not the Map", async () => {
    await renderWithConversation("/alerts");
    await userEvent.click(launcher());

    fakeSocket.push("sandbox.updated", sandboxFaketory.build({ namespace: NEXT_NS, state: "STARTING" }));
    fakeSocket.push("sandbox.updated", sandboxFaketory.build({ namespace: NEXT_NS }));
    await userEvent.click(launcher());

    await expect.element(drawer()).toBeInTheDocument();
    await expect.element(chatLog()).not.toMatchTextContent("Where is drone 1?");
  });

  it("clears the conversation when another account takes over, on any page", async () => {
    const { pinia } = await renderWithConversation("/missions");
    await userEvent.click(launcher());

    useAuthStore(pinia).user = userFaketory.build({ id: "00000000-0000-4000-8000-000000000009", role: "visitor" });
    await userEvent.click(launcher());

    await expect.element(drawer()).toBeInTheDocument();
    await expect.element(chatLog()).not.toMatchTextContent("Where is drone 1?");
  });

  it("closes the chat when its simulation stops, on any page", async () => {
    await renderWithConversation("/drones");
    await expect.element(drawer()).toBeInTheDocument();

    fakeSocket.push("sandbox.updated", fakeDb.sandbox.move({ state: "STOPPING" }));

    await expect.element(drawer()).not.toBeInTheDocument();
    await expect.element(launcher()).toBeInTheDocument();
  });

  it("opens the chat with keyboard focus on the message field", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build());
    await renderApp("/missions", "visitor");

    await userEvent.click(launcher());

    await expect.element(page.getByRole("textbox", { name: "Message" })).toHaveFocus();
  });

  it("fits the chat drawer on a phone's screen under the header, with its message box, Send and AI notice in view, at the top of the page or scrolled down", async () => {
    onTestFinished(() => page.viewport(1280, 800));
    await page.viewport(390, 664);
    const run = sandboxFaketory.build();
    fakeDb.sandbox.enable(run);
    fakeDb.drones.add(...run.drone_ids.map((id, i) => droneFaketory.build({ id, name: `Sandbox drone ${i + 1}` })));
    await renderApp("/", "visitor");
    await expect.element(page.getByText("Sandbox drone 5").first()).toBeInTheDocument();
    const header = page.getByRole("banner").element().getBoundingClientRect();

    for (const scroll of [0, document.documentElement.scrollHeight]) {
      window.scrollTo(0, scroll);
      await userEvent.click(launcher());
      await expect.element(page.getByRole("textbox", { name: "Message" })).toHaveFocus();

      const box = drawer().element().getBoundingClientRect();
      const inWindow = (testid: string) => page.getByTestId(testid).element().getBoundingClientRect().bottom <= window.innerHeight;
      expect({
        underHeader: box.top >= header.bottom - 1,
        drawerInWindow: box.bottom <= window.innerHeight + 1,
        messageInWindow: inWindow("chat-send") && page.getByRole("textbox", { name: "Message" }).element().getBoundingClientRect().bottom <= window.innerHeight,
        aiNoticeInWindow: inWindow("chat-ai-notice"),
      }).toEqual({ underHeader: true, drawerInWindow: true, messageInWindow: true, aiNoticeInWindow: true });
      await userEvent.click(drawer().getByRole("button", { name: "Close chat" }));
      await expect.element(drawer()).not.toBeInTheDocument();
    }
  });

  it("keeps the idle warning and the chat's message box, Send and AI notice on a phone's screen, at the top of the page or scrolled down", async () => {
    onTestFinished(() => page.viewport(1280, 800));
    await page.viewport(390, 844);
    const run = sandboxFaketory.build({ idle_expires_at: new Date(Date.now() + 90_000).toISOString() });
    fakeDb.sandbox.enable(run);
    fakeDb.drones.add(...run.drone_ids.map((id, i) => droneFaketory.build({ id, name: `Sandbox drone ${i + 1}` })));
    await renderApp("/", "visitor");
    const banner = page.getByRole("region", { name: "Idle warning" });
    await expect.element(banner).toBeVisible();

    for (const scroll of [0, document.documentElement.scrollHeight]) {
      window.scrollTo(0, scroll);
      await userEvent.click(launcher());
      await expect.element(page.getByRole("textbox", { name: "Message" })).toHaveFocus();

      const header = page.getByTestId("app-header").element().getBoundingClientRect();
      const warning = banner.element().getBoundingClientRect();
      const box = drawer().element().getBoundingClientRect();
      const message = page.getByRole("textbox", { name: "Message" }).element().getBoundingClientRect();
      expect({
        warningUnderHeader: Math.abs(warning.top - header.bottom) <= 1,
        drawerUnderWarning: Math.abs(box.top - warning.bottom) <= 1,
        drawerInWindow: box.bottom <= window.innerHeight + 1,
        messageInWindow: message.bottom <= window.innerHeight,
        sendInWindow: page.getByTestId("chat-send").element().getBoundingClientRect().bottom <= window.innerHeight,
        aiNoticeInWindow: page.getByTestId("chat-ai-notice").element().getBoundingClientRect().bottom <= window.innerHeight,
      }).toEqual({ warningUnderHeader: true, drawerUnderWarning: true, drawerInWindow: true, messageInWindow: true, sendInWindow: true, aiNoticeInWindow: true });
      await userEvent.click(drawer().getByRole("button", { name: "Close chat" }));
      await expect.element(drawer()).not.toBeInTheDocument();
    }
  });

  it("returns keyboard focus to the launcher after Escape", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build());
    await renderApp("/missions", "visitor");
    await userEvent.click(launcher());

    await userEvent.keyboard("{Escape}");

    await expect.element(launcher()).toHaveFocus();
  });

  it("offers the chat to an admin without a simulation and says what it needs", async () => {
    await renderApp("/alerts", "admin");

    await userEvent.click(launcher());

    await expect.element(drawer()).toMatchTextContent("Chat works with your own running simulation");
  });

  it("opens the New simulation dialog from the empty chat drawer", async () => {
    fakeDb.sandbox.enable();
    await renderApp("/alerts", "admin");
    await userEvent.click(launcher());
    await expect.element(drawer()).toBeVisible();
    await userEvent.click(drawer().getByRole("button", { name: "New simulation" }));
    await expect.element(drawer()).not.toBeInTheDocument();

    await expect.element(page.getByRole("dialog", { name: "New simulation" })).toBeVisible();
  });

  it("opens the New simulation dialog from the Fleet page that has no drones", async () => {
    fakeDb.sandbox.enable();
    await renderApp("/drones", "admin");

    await userEvent.click(page.getByRole("main").getByRole("button", { name: "New simulation" }));

    await expect.element(page.getByRole("dialog", { name: "New simulation" })).toBeInTheDocument();
  });

  it("drags the alerts splitter while chat is open", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build());
    fakeDb.alerts.add(alertFaketory.build({ id: "00000000-0000-4000-8000-0000000000a1", severity: "CRITICAL" }));
    await renderApp("/", "admin");
    await expect.element(page.getByTestId("alerts-toggle")).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(launcher());
    await expect.element(drawer()).toBeVisible();

    const handle = page.getByRole("separator", { name: "Resize map and alerts" });
    await expect.element(handle).toHaveAttribute("aria-valuenow", "420");
    const rect = handle.element().getBoundingClientRect();
    const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
    expect(handle.element().contains(hit)).toBe(true);
    const target = document.createElement("div");
    target.style.cssText = `position: absolute; width: 2px; height: 2px; left: ${rect.left + window.scrollX + rect.width / 2}px; top: ${rect.top + window.scrollY + rect.height / 2 - 51}px`;
    document.body.append(target);

    await userEvent.dragAndDrop(handle, target);
    target.remove();

    await expect.element(handle).toHaveAttribute("aria-valuenow", "370");
  });

  it("lets Pick on map work on the Map page only, and says why elsewhere", async () => {
    fakeDb.sandbox.enable(sandboxFaketory.build());
    const { router } = await renderApp("/", "visitor");
    await userEvent.click(launcher());
    await expect.element(page.getByRole("button", { name: "Pick on map" })).not.toHaveAttribute("aria-disabled");
    await userEvent.click(launcher());

    await router.push("/alerts");
    await userEvent.click(launcher());

    const pick = page.getByRole("button", { name: "Pick on map" });
    await expect.element(pick).toHaveAttribute("aria-disabled", "true");
    await expect.element(pick).toHaveAccessibleDescription("Pick on map works on the Map page");
  });
});
