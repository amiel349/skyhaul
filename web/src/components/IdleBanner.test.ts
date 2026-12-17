import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { noteServerDate } from "../api/serverClock";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { sandboxEndpoints } from "../../tests/fake-endpoints";
import { sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import IdleBanner from "./IdleBanner.vue";

const NOW = Date.parse("2026-01-01T12:00:00Z");
const inSeconds = (seconds: number) => new Date(NOW + seconds * 1000).toISOString();

// A running simulation that expires `seconds` from NOW. Only the clock and the countdown's interval are faked.
async function renderBanner(seconds: number) {
  vi.useFakeTimers({ now: NOW, toFake: ["Date", "setInterval", "clearInterval"] });
  fakeDb.sandbox.enable(sandboxFaketory.build({ idle_expires_at: inSeconds(seconds) }));
  const view = await renderComponent(IdleBanner, { user: { role: "visitor" }, realtime: true });
  await useSandboxStore(view.pinia).refresh();
}

const banner = () => page.getByRole("region", { name: "Idle warning" });
const countdown = () => page.getByRole("timer");

describe("IdleBanner", () => {
  it("appears 2 minutes before the expiry and counts down without sending anything", async () => {
    await renderBanner(121);
    await expect.element(banner()).not.toBeInTheDocument();

    await vi.advanceTimersByTimeAsync(1000);
    await expect.element(countdown()).toHaveTextContent("2:00");
    await expect.element(banner()).toMatchTextContent("Stops in 2:00 for inactivity");
    await vi.advanceTimersByTimeAsync(55_000);

    await expect.element(countdown()).toHaveTextContent("1:05");
    await vi.advanceTimersByTimeAsync(70_000);
    await expect.element(banner()).toMatchTextContent("Stops for inactivity at any moment");
    expect(fakeDb.sandbox.reads).toBe(1); // only the read that set the test up
  });

  it("Keep going reads the simulation once and leaves with the server's new expiry", async () => {
    await renderBanner(90);
    await expect.element(banner()).toBeInTheDocument();
    fakeDb.sandbox.move({ idle_expires_at: inSeconds(600) }); // what that read's activity does

    await userEvent.click(page.getByRole("button", { name: "Keep going" }));

    await expect.element(banner()).not.toBeInTheDocument();
    expect(fakeDb.sandbox.reads).toBe(2);
  });

  it("follows an expiry that sandbox.updated moved after some other call", async () => {
    await renderBanner(90);
    await expect.element(banner()).toBeInTheDocument();

    fakeSocket.push("sandbox.updated", fakeDb.sandbox.move({ idle_expires_at: inSeconds(600) }));

    await expect.element(banner()).not.toBeInTheDocument();
  });

  it("stays, and says so, when Keep going cannot reach the server", async () => {
    await renderBanner(90);
    worker.use(sandboxEndpoints.respondWith("get", 500));

    await userEvent.click(page.getByRole("button", { name: "Keep going" }));

    await expect.element(page.getByText("Could not reach the server. Try again.")).toBeInTheDocument();
    await expect.element(banner()).toBeInTheDocument();
  });

  it("counts down on the server's clock when the browser's is minutes off", async () => {
    await renderBanner(600);
    await expect.element(banner()).not.toBeInTheDocument();

    // The server says it is already 8.5 minutes later than this browser thinks.
    noteServerDate(new Response(null, { headers: { Date: new Date(NOW + 510_000).toUTCString() } }));
    await vi.advanceTimersByTimeAsync(1000);

    await expect.element(countdown()).toHaveTextContent("1:29");
  });

  it("is one short line with Keep going, and has no accessibility violations in both themes", async () => {
    await renderBanner(90);
    await expect.element(banner()).toBeInTheDocument();

    expect(banner().element().getBoundingClientRect().height).toBeLessThan(60);
    for (const theme of THEMES) {
      useTheme(theme);
      expect(await axeViolations()).toEqual([]);
    }
  });
});
