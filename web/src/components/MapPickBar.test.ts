import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { THEMES, axeViolations, useTheme } from "../../tests/axe";
import { renderComponent } from "../../tests/render";
import { useMapPickStore } from "../stores/mapPick";
import MapPickBar from "./MapPickBar.vue";

const bar = () => page.getByRole("group", { name: "Pick on map" });

async function renderBar() {
  const view = await renderComponent(MapPickBar);
  return { view, pick: useMapPickStore(view.pinia) };
}

describe("MapPickBar", () => {
  it("is not there while nothing is being picked", async () => {
    await renderBar();

    await expect.element(bar()).not.toBeInTheDocument();
  });

  it("asks for the GoTo target, with Use map centre and Cancel", async () => {
    const { pick } = await renderBar();

    pick.start();

    await expect.element(bar().getByText("Pick the target")).toBeInTheDocument();
    await expect.element(bar().getByRole("button", { name: "Use map centre" })).toBeInTheDocument();
    await userEvent.click(bar().getByRole("button", { name: "Cancel" }));
    expect(pick.active).toBe(false);
  });

  it("counts the waypoints of a mission and ends with Done", async () => {
    const { pick } = await renderBar();
    pick.startRoute();
    pick.setRoute({ points: [{ lat: 32, lon: 34.8 }, { lat: 32.01, lon: 34.8 }], current: null });

    await expect.element(bar().getByText("Add waypoints")).toBeInTheDocument();
    await expect.element(bar().getByText("2 waypoints")).toBeInTheDocument();
    expect(bar().getByRole("button", { name: "Cancel" }).elements()).toHaveLength(0);
    await userEvent.click(bar().getByRole("button", { name: "Done" }));

    expect(pick.routing).toBe(false);
  });

  it("counts the start points of a new simulation, and refuses a point outside the demo area", async () => {
    const { pick } = await renderBar();
    pick.startPlacing(3);
    pick.pick(32.05, 34.8); // inside the demo area

    await expect.element(bar().getByText("Place start points")).toBeInTheDocument();
    await expect.element(bar().getByText("Drone 2 of 3")).toBeInTheDocument();
    pick.pick(10, 10);
    await expect.element(page.getByRole("alert")).toHaveTextContent("Pick a point inside the demo area");
  });

  it("is the pick bar of SkyhaulAI's Pick on map too", async () => {
    const { pick } = await renderBar();

    pick.startPin();

    await expect.element(bar().getByText("Pick a point for SkyhaulAI")).toBeInTheDocument();
    await userEvent.click(bar().getByRole("button", { name: "Cancel" }));
    expect(pick.pinning).toBe(false);
  });

  it("asks the map for its centre when Use map centre is pressed", async () => {
    const { view, pick } = await renderBar();
    pick.start();

    await userEvent.click(page.getByRole("button", { name: "Use map centre" }));

    expect(view.emitted("use-centre")).toHaveLength(1);
  });

  it("ends pick mode with Escape", async () => {
    const { pick } = await renderBar();
    pick.start();

    await userEvent.keyboard("{Escape}");

    expect(pick.active).toBe(false);
    await expect.element(bar()).not.toBeInTheDocument();
  });

  it("moves the keyboard onto the bar when placing starts", async () => {
    const { pick } = await renderBar();

    pick.startPlacing(2);

    await expect.element(page.getByRole("button", { name: "Use map centre" })).toHaveFocus();
  });

  it("warns, once the target is set, that it lies outside the demo area", async () => {
    const { pick } = await renderBar();

    pick.pick(10, 10);

    await expect.element(page.getByRole("status")).toHaveTextContent("Outside the demo area, the drone may refuse it");
  });

  it.each(THEMES)("has no accessibility violations in the %s theme", async (theme) => {
    useTheme(theme);
    const { pick } = await renderBar();
    pick.startPlacing(2);
    await expect.element(bar()).toBeInTheDocument();

    expect(await axeViolations()).toEqual([]);
  });

  it("wraps on a phone: every button stays inside a 390 px screen", async () => {
    const { view, pick } = await renderBar();
    (view.container as HTMLElement).style.width = "390px";
    pick.startRoute();

    await expect.element(bar()).toBeInTheDocument();
    for (const button of bar().getByRole("button").elements()) {
      expect(button.getBoundingClientRect().right).toBeLessThanOrEqual(390);
    }
  });
});
