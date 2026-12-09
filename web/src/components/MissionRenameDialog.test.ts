import { droneFaketory, missionFaketory } from "../../tests/faketories";
import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { fakeDb } from "../../tests/fake-db";
import { missionEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import MissionRenameDialog from "./MissionRenameDialog.vue";

const field = () => page.getByRole("textbox", { name: "Mission name" });
const button = (name: string) => page.getByRole("button", { name, exact: true });

/** Mounted closed and then opened on a mission, as the app does it. */
async function renderOpen(name: string | null = "Harbour run") {
  fakeDb.drones.add(droneFaketory.build({ id: "d1", name: "Alpha" }));
  const mission = missionFaketory.build({ id: "m1", name });
  fakeDb.missions.add(mission);
  const view = await renderComponent(MissionRenameDialog, { props: { mission: undefined }, user: { role: "dispatcher" } });
  await view.rerender({ mission });
  return view;
}

describe("MissionRenameDialog", () => {
  it("opens with the current name in the name field, which has the focus", async () => {
    await renderOpen();

    await expect.element(page.getByRole("dialog", { name: "Rename the mission" })).toBeInTheDocument();
    await expect.element(field()).toHaveFocus();
    await expect.element(field()).toHaveValue("Harbour run");
  });

  it("saves the trimmed name with the button and closes as renamed", async () => {
    const view = await renderOpen();

    await userEvent.fill(field(), "  Pier run ");
    await userEvent.click(button("Save name"));

    await expect.poll(() => view.emitted().close).toEqual([[true]]);
    expect(fakeDb.missions.requests).toMatchObject([{ action: "rename", id: "m1", body: { name: "Pier run" } }]);
  });

  it("saves with Enter", async () => {
    const view = await renderOpen();

    await userEvent.fill(field(), "Night run");
    await userEvent.keyboard("{Enter}");

    await expect.poll(() => view.emitted().close).toEqual([[true]]);
  });

  it("clears the name when the field is empty, so the computed title is used", async () => {
    await renderOpen();

    await userEvent.fill(field(), "");
    await userEvent.click(button("Save name"));

    await expect.poll(() => fakeDb.missions.requests).toMatchObject([{ action: "rename", body: { name: null } }]);
  });

  it("closes as not renamed on Cancel and sends nothing", async () => {
    const view = await renderOpen();

    await userEvent.click(button("Cancel"));

    expect(view.emitted().close).toEqual([[false]]);
    expect(fakeDb.missions.requests).toEqual([]);
  });

  it("shows the server's message next to the field and stays open when the rename is refused", async () => {
    worker.use(missionEndpoints.respondWith("rename", 422, { fields: { name: ["Name has a control character"] } }));
    const view = await renderOpen();

    await userEvent.fill(field(), "bad");
    await userEvent.click(button("Save name"));

    await expect.element(page.getByRole("alert")).toHaveTextContent("Name has a control character");
    await expect.element(field()).toBeInvalid();
    expect(view.emitted().close).toBeUndefined();
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderOpen();

    expect(await axeViolations()).toEqual([]);
  });
});
