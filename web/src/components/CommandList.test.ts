import { commandFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import type { Command } from "../api/types";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { fakeSocket } from "../../tests/fake-socket";
import { renderComponent } from "../../tests/render";
import CommandList from "./CommandList.vue";

// A router, because the admin's "See all in Logs" is a link to the Logs page.
async function renderList(role: "dispatcher" | "admin" = "dispatcher") {
  await renderComponent(CommandList, { props: { droneId: "d1" }, route: "/", user: { role }, realtime: true });
}

const id = (n: number) => `00000000-0000-4000-8000-0000000000${String(n).padStart(2, "0")}`;
const shown = (text: string) => page.getByText(text, { exact: true });
const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const items = () => page.getByRole("listitem");
const rowToggle = (type: string) => page.getByRole("button", { name: new RegExp(`^${type}\\b`) });

describe("CommandList", () => {
  it("loads the history when it opens and shows it newest first, one line each: type, outcome and how long ago", async () => {
    fakeDb.commands.add(
      commandFaketory.build({ id: id(1), type: "ARM", status: "ACKED", created_at: "2026-01-01T00:00:00Z" }),
      commandFaketory.build({ id: id(2), type: "LAND", status: "SENT", created_at: "2026-01-01T00:05:00Z" }),
    );

    await renderList();

    await expect.element(page.getByRole("list", { name: "Commands of this drone" })).toBeInTheDocument();
    await expect.element(items().nth(1)).toBeInTheDocument();
    await expect.element(items().nth(0)).toMatchTextContent("Land");
    await expect.element(items().nth(0)).toMatchTextContent("Sent");
    await expect.element(items().nth(1)).toMatchTextContent("Arm");
    await expect.element(items().nth(1)).toMatchTextContent("Accepted");
    await expect.element(items().nth(1).getByRole("time")).toBeInTheDocument();
    expect(fakeDb.commands.listed).toEqual(["d1"]);
  });

  it("shows only the last five commands", async () => {
    fakeDb.commands.add(
      ...[1, 2, 3, 4, 5, 6, 7].map((n) => commandFaketory.build({ id: id(n), type: "ARM", created_at: `2026-01-01T00:0${n}:00Z` })),
    );

    await renderList();

    await expect.element(items().nth(4)).toBeInTheDocument();
    expect(items().elements()).toHaveLength(5);
  });

  it("keeps the payload and the exact time (UTC and local) under the row until it is opened", async () => {
    fakeDb.commands.add(
      commandFaketory.build({ id: id(1), type: "TAKEOFF", payload: { altitude_m: 15 } as unknown as Command["payload"], created_at: "2026-01-01T00:00:00Z" }),
    );
    await renderList();
    await expect.element(page.getByText("altitude_m 15")).not.toBeInTheDocument();

    await userEvent.click(rowToggle("Take off"));

    await expect.element(rowToggle("Take off")).toHaveAttribute("aria-expanded", "true");
    await expect.element(page.getByText("altitude_m 15")).toBeInTheDocument();
    // The row's relative time carries the same text in its tooltip, so the detail is found by its test id.
    await expect.element(page.getByTestId(`command-time-${id(1)}`)).toMatchTextContent("2026-01-01 00:00:00 UTC · local ");
    await userEvent.click(rowToggle("Take off"));
    await expect.element(page.getByText("altitude_m 15")).not.toBeInTheDocument();
  });

  it("opens and closes a row from the keyboard", async () => {
    fakeDb.commands.add(commandFaketory.build({ id: id(1), type: "TAKEOFF", payload: { altitude_m: 15 } as unknown as Command["payload"] }));
    await renderList();
    await expect.element(rowToggle("Take off")).toBeInTheDocument();
    (rowToggle("Take off").element() as HTMLElement).focus();

    await userEvent.keyboard("{Enter}");
    await expect.element(page.getByText("altitude_m 15")).toBeInTheDocument();
    await userEvent.keyboard(" ");

    await expect.element(page.getByText("altitude_m 15")).not.toBeInTheDocument();
  });

  it("summarises a list in the payload by its size instead of printing [object Object]", async () => {
    fakeDb.commands.add(
      commandFaketory.build({
        id: id(1),
        type: "START_MISSION",
        // The generated type is Record<string, never> (a known contract gap); the real payload has values.
        payload: {
          mission_id: "m1",
          waypoints: [
            { lat: 32.07, lon: 34.8, altitude_m: 40 },
            { lat: 32.08, lon: 34.81, altitude_m: 40 },
            { lat: 32.09, lon: 34.82, altitude_m: 40 },
          ],
        } as unknown as Command["payload"],
      }),
    );
    await renderList();

    await userEvent.click(rowToggle("Start mission"));

    await expect.element(page.getByText("mission_id m1, waypoints 3 items")).toBeInTheDocument();
    await expect.element(page.getByText("[object Object]")).not.toBeInTheDocument();
  });

  it("says No commands yet when the drone has none", async () => {
    await renderList();

    await expect.element(shown("No commands yet")).toBeInTheDocument();
  });

  it("changes the status of a row in place when command.updated arrives", async () => {
    fakeDb.commands.add(commandFaketory.build({ id: id(1), status: "SENT" }));
    await renderList();
    await expect.element(shown("Sent")).toBeInTheDocument();

    fakeSocket.push("command.updated", commandFaketory.build({ id: id(1), status: "ACKED" }));

    await expect.element(shown("Accepted")).toBeInTheDocument();
    expect(items().elements()).toHaveLength(1);
  });

  it("says Rejected and the reason on the row of a NACK, and the detail, as text never HTML, when it is opened", async () => {
    const hostile = '<img src=x onerror="alert(1)">';
    fakeDb.commands.add(commandFaketory.build({ id: id(1), status: "NACKED", nack_reason: "INVALID_STATE", nack_detail: hostile }));
    await renderList();

    await expect.element(items().first()).toMatchTextContent("Invalid flight state");
    await userEvent.click(rowToggle("Arm"));

    await expect.element(page.getByText(new RegExp(escapeRegExp(hostile)))).toBeInTheDocument();
    expect(page.getByRole("img").elements()).toHaveLength(0);
    await expect.element(page.getByText("ARM · NACKED · INVALID_STATE", { exact: true })).toBeVisible();
  });

  it("says Simulated rejection when the drone refuses a command because of the demo fault", async () => {
    const sent = commandFaketory.build({ id: id(1), status: "SENT" });
    fakeDb.commands.add(sent);
    await renderList();
    await expect.element(shown("Sent")).toBeInTheDocument();

    fakeSocket.push("command.updated", { ...sent, status: "NACKED", nack_reason: "INJECTED" });

    await expect.element(items().first()).toMatchTextContent("Rejected");
    await expect.element(items().first()).toMatchTextContent("Simulated rejection");
  });

  it("shows No reply from drone for TIMED_OUT, then the new status with Late reply", async () => {
    fakeDb.commands.add(commandFaketory.build({ id: id(1), status: "TIMED_OUT" }));
    await renderList();
    await expect.element(shown("No reply from drone")).toBeInTheDocument();

    fakeSocket.push("command.updated", commandFaketory.build({ id: id(1), status: "ACKED", late: true }));

    await expect.element(shown("Accepted")).toBeInTheDocument();
    await expect.element(shown("Late reply")).toBeInTheDocument();
  });

  it("shows Not sent to the drone for FAILED", async () => {
    fakeDb.commands.add(commandFaketory.build({ id: id(1), status: "FAILED" }));

    await renderList();

    await expect.element(shown("Not sent to the drone")).toBeInTheDocument();
  });

  it("offers See all in Logs to an admin only", async () => {
    fakeDb.commands.add(commandFaketory.build({ id: id(1) }));

    await renderList("admin");
    await expect.element(page.getByRole("link", { name: "See all in Logs" })).toHaveAttribute("href", "/logs");
  });

  it("offers no link to the Logs to a dispatcher", async () => {
    fakeDb.commands.add(commandFaketory.build({ id: id(1) }));

    await renderList("dispatcher");

    await expect.element(rowToggle("Arm")).toBeInTheDocument();
    await expect.element(page.getByRole("link", { name: "See all in Logs" })).not.toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    fakeDb.commands.add(
      commandFaketory.build({ id: id(1), status: "NACKED", nack_reason: "INVALID_STATE", nack_detail: "not flying" }),
      commandFaketory.build({ id: id(2), type: "LAND", status: "ACKED", late: true }),
    );
    await renderList("admin");
    await userEvent.click(rowToggle("Arm"));
    await expect.element(page.getByText("not flying")).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });
});
