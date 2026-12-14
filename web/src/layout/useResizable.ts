import { computed, onBeforeUnmount, onMounted, reactive, ref, watch, type Ref } from "vue";

// Layout sizes only (three numbers). Never put the token or anything else under this key (ADR 0015).
export const LAYOUT_KEY = "skyhaul.layout";

export interface LayoutSizes {
  fleet: number; // fleet list width, px
  panel: number; // drone panel width, px
  map: number; // map card height, px
}

export const DEFAULTS: LayoutSizes = { fleet: 300, panel: 340, map: 420 };
export const SIDE_MIN = 200;
export const SIDE_MAX = 480;
export const CENTER_MIN = 320;
export const MAP_MIN = 240;
export const ALERTS_MIN = 120;
const GUTTERS = 24; // two 12px vertical dividers
const CHROME = 150; // page padding, top bar, gaps and the map/alerts divider

const clamp = (v: number, lo: number, hi: number): number => Math.min(Math.max(v, lo), Math.max(lo, hi));

type StoredLayout = Pick<LayoutSizes, "fleet" | "panel"> & { map?: number };

function readLayout(): StoredLayout | undefined {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "null");
    if (typeof raw !== "object" || raw === null) return;
    const r = raw as Record<string, unknown>;
    const ok = (v: unknown, lo: number, hi: number): v is number =>
      typeof v === "number" && Number.isFinite(v) && v >= lo && v <= hi;
    if (ok(r.fleet, SIDE_MIN, SIDE_MAX) && ok(r.panel, SIDE_MIN, SIDE_MAX) && (r.map === undefined || ok(r.map, MAP_MIN, 4000))) {
      return { fleet: r.fleet, panel: r.panel, ...(r.map === undefined ? {} : { map: r.map }) };
    }
  } catch {
    // unreadable storage or bad JSON: use the defaults
  }
  return undefined;
}

export function readSizes(): LayoutSizes {
  return { ...DEFAULTS, ...readLayout() };
}

function writeSizes(sizes: LayoutSizes, customMap: boolean): void {
  try {
    const { fleet, panel, map } = sizes;
    localStorage.setItem(LAYOUT_KEY, JSON.stringify({ fleet, panel, ...(customMap ? { map } : {}) }));
  } catch {
    // storage may be blocked; the layout still works for this session
  }
}

export function useResizable(column?: Ref<HTMLElement | null>, trayReserve?: Ref<number>) {
  const stored = readLayout();
  const sizes = reactive<LayoutSizes>({ ...DEFAULTS, ...stored });
  const customMap = ref(stored?.map !== undefined);
  const columnHeight = ref(0);
  // Measure the grid track itself, which also reflects the idle banner and narrow stacked layout.
  watch(() => column?.value, (element, _, onCleanup) => {
    if (!element) return;
    const observe = new ResizeObserver(() => { columnHeight.value = element.clientHeight; });
    observe.observe(element);
    onCleanup(() => observe.disconnect());
  }, { flush: "post" });
  const view = reactive({ w: window.innerWidth, h: window.innerHeight });

  const limits = computed(() => ({
    fleet: {
      min: SIDE_MIN,
      max: Math.max(SIDE_MIN, Math.min(SIDE_MAX, view.w - sizes.panel - GUTTERS - CENTER_MIN)),
    },
    panel: {
      min: SIDE_MIN,
      max: Math.max(SIDE_MIN, Math.min(SIDE_MAX, view.w - sizes.fleet - GUTTERS - CENTER_MIN)),
    },
    map: { min: MAP_MIN, max: Math.max(MAP_MIN, (columnHeight.value ? columnHeight.value - 12 : view.h - CHROME) - (trayReserve?.value ?? ALERTS_MIN)) },
  }));

  function fitSize(name: keyof LayoutSizes, value: number): void {
    const { min, max } = limits.value[name];
    sizes[name] = Math.round(clamp(value, min, max));
  }
  function set(name: keyof LayoutSizes, value: number): void {
    if (name === "map") customMap.value = true;
    fitSize(name, value);
  }
  function reset(name: keyof LayoutSizes): void {
    if (name === "map") customMap.value = false;
    fitSize(name, DEFAULTS[name]);
  }
  function fit(): void {
    view.w = window.innerWidth;
    view.h = window.innerHeight;
    fitSize("fleet", sizes.fleet);
    fitSize("panel", sizes.panel);
  }

  onMounted(() => {
    window.addEventListener("resize", fit);
    fit();
  });
  onBeforeUnmount(() => window.removeEventListener("resize", fit));
  watch([sizes, customMap], () => writeSizes(sizes, customMap.value));

  return { sizes, limits, customMap, set, reset };
}
