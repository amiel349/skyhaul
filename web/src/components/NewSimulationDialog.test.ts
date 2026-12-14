import { page, userEvent } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import area from "../../../contracts/geo/demo-area.v1.json";
import { useMapPickStore } from "../stores/mapPick";
import { useSandboxStore } from "../stores/sandbox";
import { fakeDb } from "../../tests/fake-db";
import { sandboxEndpoints } from "../../tests/fake-endpoints";
import { sandboxFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import NewSimulationDialog from "./NewSimulationDialog.vue";

// Renders only the dialog. It is mounted closed and then opened, as the app does it (the test renderer
// moves the nodes after mounting, and a moved dialog stops being modal). The sandbox store learns what
// is running from the fake GET /sandbox.
async function renderDialog(current: ReturnType<typeof sandboxFaketory.build> | null = null) {
  fakeDb.sandbox.enable(current);
  const view = await renderComponent(NewSimulationDialog, { props: { open: false }, user: { role: "visitor" } });
  await useSandboxStore(view.pinia).refresh();
  await view.rerender({ open: true });
  return { view, mapPick: useMapPickStore(view.pinia) };
}

afterEach(() => page.viewport(1280, 800));

const dialog = () => page.getByRole("dialog", { name: "New simulation" });
const drones = () => page.getByRole("spinbutton", { name: "Drones" });
const patrols = () => page.getByRole("switch", { name: "Patrol missions" });
const submit = () => page.getByRole("button", { name: "Start simulation" });
const warning = () => page.getByText(/This replaces the current simulation/);

describe("NewSimulationDialog", () => {
  it("starts 5 drones at random points with patrols on by default, then closes", async () => {
    const { view } = await renderDialog();
    await expect.element(drones()).toHaveValue(5);
    await expect.element(page.getByRole("radio", { name: "Random" })).toBeChecked();
    await expect.element(patrols()).toBeChecked();
    await expect.element(warning()).not.toBeInTheDocument();

    await userEvent.click(submit());

    await expect.poll(() => view.emitted("close")).toHaveLength(1);
    expect(fakeDb.sandbox.starts).toEqual([{ drone_count: 5, patrols: true }]);
  });

  it("says the drones wait on the ground only while patrols are off", async () => {
    const hint = "The drones wait on the ground for your commands.";
    await renderDialog();
    await expect.element(patrols()).toBeChecked();
    await expect.element(page.getByText(hint)).not.toBeInTheDocument();

    await userEvent.click(patrols());

    await expect.element(patrols()).toHaveAccessibleDescription(hint);
  });

  it("steps from 1 to 10 and sends the chosen count without patrols", async () => {
    await renderDialog();
    await expect.element(page.getByRole("button", { name: "Fewer drones" })).toBeEnabled();
    await expect.element(page.getByRole("button", { name: "More drones" })).toBeEnabled();

    await userEvent.fill(drones(), "10");
    await expect.element(page.getByRole("button", { name: "More drones" })).toBeDisabled();
    await userEvent.fill(drones(), "1");
    await expect.element(page.getByRole("button", { name: "Fewer drones" })).toBeDisabled();
    await userEvent.click(page.getByRole("button", { name: "More drones" }));
    await expect.element(drones()).toHaveValue(2);
    await userEvent.fill(drones(), "10");
    await userEvent.click(patrols());
    await userEvent.click(submit());

    await expect.poll(() => fakeDb.sandbox.starts).toEqual([{ drone_count: 10, patrols: false }]);
  });

  it("warns that it replaces the current run, and Escape closes it without starting anything", async () => {
    const { view } = await renderDialog(sandboxFaketory.build({ state: "RUNNING" }));
    await expect.element(warning()).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");

    await expect.poll(() => view.emitted("close")).toHaveLength(1);
    expect(fakeDb.sandbox.starts).toEqual([]);
  });

  it("steps aside while the points are picked on the map and sends one point per drone", async () => {
    const { mapPick } = await renderDialog();
    await userEvent.fill(drones(), "2");
    await userEvent.click(page.getByRole("radio", { name: "Pick on the map" }));
    await expect.element(submit()).toBeDisabled();

    await userEvent.click(page.getByRole("button", { name: "Place on the map" }));
    await expect.element(dialog()).not.toBeInTheDocument();
    // The two clicks on the map, which is another component's part.
    mapPick.pick(area.center.lat, area.center.lon);
    mapPick.pick(area.bounds.lat_min, area.bounds.lon_min);

    await expect.element(page.getByText("2 of 2 placed")).toBeInTheDocument();
    await userEvent.click(submit());
    await expect.poll(() => fakeDb.sandbox.starts).toEqual([
      {
        drone_count: 2,
        patrols: true,
        positions: [
          { lat: area.center.lat, lon: area.center.lon },
          { lat: area.bounds.lat_min, lon: area.bounds.lon_min },
        ],
      },
    ]);
    // The fake records the request on arrival; the dialog clears the points only once the reply is back.
    await expect.poll(() => mapPick.positions).toEqual([]);
  });

  it("stays open and says why when the server refuses while a run goes on", async () => {
    const { view } = await renderDialog(sandboxFaketory.build({ state: "RUNNING" }));
    worker.use(sandboxEndpoints.startRefused(503, "sandbox_capacity"));

    await userEvent.click(submit());

    await expect.element(page.getByRole("alert")).toMatchTextContent("All demo simulators are busy");
    await expect.element(dialog()).toBeInTheDocument();
    expect(view.emitted("close")).toBeUndefined();
  });

  it.each([390, 1100])("keeps the dialog inside the page at %i px", async (width) => {
    await page.viewport(width, 800);
    await renderDialog();

    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    await renderDialog();

    expect(await axeViolations()).toEqual([]);
  });
});
