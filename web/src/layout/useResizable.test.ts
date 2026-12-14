import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent } from "vue";
import { LAYOUT_KEY, readSizes, useResizable } from "./useResizable";

afterEach(() => localStorage.clear());

// useResizable hooks into the component lifecycle, so it runs inside a tiny host.
function host() {
  let api!: ReturnType<typeof useResizable>;
  const wrapper = mount(
    defineComponent({
      setup() {
        api = useResizable();
        return () => null;
      },
    }),
  );
  return { api, wrapper };
}

describe("useResizable", () => {
  it("opens the fleet list at 300 px, and a width stored earlier keeps winning", () => {
    expect(host().api.sizes.fleet).toBe(300);

    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ fleet: 240, panel: 340 }));

    expect(host().api.sizes.fleet).toBe(240);
  });

  it("keeps sizes within limits, and reset goes back to the default", () => {
    const { api } = host();

    api.set("fleet", 10);
    expect(api.sizes.fleet).toBe(api.limits.value.fleet.min);
    api.set("fleet", 9999);
    expect(api.sizes.fleet).toBe(api.limits.value.fleet.max);
    api.reset("fleet");
    expect(api.sizes.fleet).toBe(300);
  });

  it("keeps the automatic tray height after a side resize and restores it after a map reset", async () => {
    const { api } = host();
    api.set("fleet", 320);
    await vi.waitFor(() => expect(readSizes().fleet).toBe(320));
    expect(host().api.customMap.value).toBe(false);

    api.set("map", 400);
    await vi.waitFor(() => expect(readSizes().map).toBe(400));
    expect(host().api.customMap.value).toBe(true);

    api.reset("map");
    await vi.waitFor(() => expect(readSizes().map).toBe(420));
    expect(host().api.customMap.value).toBe(false);
  });

  it("saves sizes, restores them, and ignores bad stored data", async () => {
    const first = host();
    first.api.set("map", 404);
    await vi.waitFor(() =>
      expect(JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "{}")).toEqual({ fleet: 300, panel: 340, map: 404 }),
    );
    expect(readSizes().map).toBe(404);

    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ fleet: "wide", panel: 9999, map: 1 }));
    expect(readSizes()).toEqual({ fleet: 300, panel: 340, map: 420 });
  });
});
