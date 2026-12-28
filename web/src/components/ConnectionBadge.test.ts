import { page } from "vitest/browser";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useConnectionStore } from "../stores/connection";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { sandboxFaketory } from "../../tests/faketories";
import ConnectionBadge from "./ConnectionBadge.vue";
import { renderComponent } from "../../tests/render";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";

const badge = () => page.getByTestId("connection-badge");

afterEach(() => page.viewport(1280, 800)); // a narrow test must not leave the next one narrow

describe("ConnectionBadge", () => {
  it("shows nothing to a visitor with no running simulation, and Offline once one runs", async () => {
    fakeDb.sandbox.enable(null);
    const { pinia } = await renderComponent(ConnectionBadge, { user: { role: "visitor" }, realtime: true });
    const sandbox = useSandboxStore(pinia);
    await sandbox.init();
    useConnectionStore(pinia).set("offline");

    await expect.element(badge()).not.toBeInTheDocument();

    fakeSocket.push("sandbox.updated", sandboxFaketory.build({ state: "RUNNING" }));

    await expect.element(page.getByRole("status")).toMatchTextContent("Offline, data may be stale");
  });

  it("is quiet while the feed is live: a dot and the word Live, no alert and no chip", async () => {
    const { pinia } = await renderComponent(ConnectionBadge);

    useConnectionStore(pinia).set("live");

    await expect.element(page.getByText("Live", { exact: true })).toBeVisible();
    await expect.element(badge()).toHaveAttribute("data-status", "live");
    await expect.element(page.getByRole("status")).not.toBeInTheDocument();
  });

  it("shows one Reconnecting chip while the socket is down", async () => {
    const { pinia } = await renderComponent(ConnectionBadge);

    useConnectionStore(pinia).set("reconnecting");

    await expect.element(page.getByRole("status")).toHaveTextContent("Reconnecting…");
    await expect.element(page.getByText("Reconnecting", { exact: false })).toHaveLength(1);
  });

  it("shows an Offline chip with the age of the last update", async () => {
    vi.useFakeTimers({ now: Date.parse("2026-01-01T12:00:00Z"), toFake: ["Date", "setInterval", "clearInterval"] });
    const { pinia } = await renderComponent(ConnectionBadge);
    const connection = useConnectionStore(pinia);
    connection.set("live");
    connection.touch();

    connection.set("offline");
    await vi.advanceTimersByTimeAsync(3 * 60_000);

    await expect.element(page.getByRole("status")).toMatchTextContent("Offline, data may be stale");
    await expect.element(page.getByRole("status")).toMatchTextContent("3 min ago");
    await expect.element(badge()).toHaveAttribute("data-status", "offline");
  });

  it("says only Offline under 1440 px, with the whole sentence in its text and in a tooltip on focus", async () => {
    await page.viewport(1100, 800);
    const { pinia } = await renderComponent(ConnectionBadge);

    useConnectionStore(pinia).set("offline");

    await expect.element(page.getByRole("status")).toHaveTextContent("Offline, data may be stale");
    expect(page.getByText(", data may be stale").element().getBoundingClientRect().width).toBeLessThanOrEqual(1);
    badge().element().focus();
    await expect.element(page.getByRole("tooltip")).toHaveTextContent("Offline, data may be stale");
  });

  it("has no accessibility violations in any state, in both themes", async () => {
    const { pinia } = await renderComponent(ConnectionBadge);
    const connection = useConnectionStore(pinia);
    connection.touch();

    for (const theme of THEMES) {
      useTheme(theme);
      for (const status of ["live", "reconnecting", "offline"] as const) {
        connection.set(status);
        await expect.element(badge()).toHaveAttribute("data-status", status);
        expect(await axeViolations()).toEqual([]);
      }
    }
  });
});
