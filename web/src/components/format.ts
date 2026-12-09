/** Text shown when a value has not arrived yet. Never "null" and never a made-up 0. */
export const NO_DATA = "No data";

/** `2026-01-01 00:00:10 UTC`, so the text does not depend on the browser's locale or zone. */
export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return NO_DATA;
  const time = Date.parse(iso);
  if (Number.isNaN(time)) return NO_DATA;
  return `${new Date(time).toISOString().slice(0, 19).replace("T", " ")} UTC`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const two = (n: number): string => String(n).padStart(2, "0");

/**
 * How long ago, for a cell: `just now` (under 10 s), `12 s ago`, `4 min ago`, then the clock time
 * (`14:05`) for the rest of the same local day and `8 Dec 14:05` for older times (`8 Dec 2025 14:05`
 * from another year). A time ahead of `nowMs` is "just now". Clock times are in the browser's zone;
 * the exact UTC and local time are in `formatExact`.
 */
export function formatAgo(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return NO_DATA;
  const time = Date.parse(iso);
  if (Number.isNaN(time)) return NO_DATA;
  const seconds = Math.floor((nowMs - time) / 1000);
  if (seconds < 10) return "just now";
  if (seconds < 60) return `${seconds} s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const at = new Date(time);
  const now = new Date(nowMs);
  const clock = `${two(at.getHours())}:${two(at.getMinutes())}`;
  if (at.toDateString() === now.toDateString()) return clock;
  const year = at.getFullYear() === now.getFullYear() ? "" : ` ${at.getFullYear()}`;
  return `${at.getDate()} ${MONTHS[at.getMonth()]}${year} ${clock}`;
}

export interface ExactTime {
  /** `2026-01-01 00:00:10 UTC` */
  utc: string;
  /** `2026-01-01 02:00:10 GMT+2`, in the browser's zone. */
  local: string;
}

/** The exact time twice, for a tooltip and screen readers. `null` when there is no valid time. */
export function formatExact(iso: string | null | undefined): ExactTime | null {
  if (!iso) return null;
  const time = Date.parse(iso);
  if (Number.isNaN(time)) return null;
  const at = new Date(time);
  const zone = new Intl.DateTimeFormat("en-GB", { timeZoneName: "short" })
    .formatToParts(at)
    .find((part) => part.type === "timeZoneName")?.value;
  const date = `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
  const clock = `${two(at.getHours())}:${two(at.getMinutes())}:${two(at.getSeconds())}`;
  return { utc: formatTimestamp(iso), local: `${date} ${clock}${zone ? ` ${zone}` : ""}` };
}

/** An enum as a status word: `TAKING_OFF` is "Taking off", `LOST` is "Lost". The enum stays in `data-state`. */
export function humanize(value: string): string {
  const words = value.toLowerCase().replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return NO_DATA;
  const whole = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(whole / 60);
  const rest = whole % 60;
  if (minutes === 0) return `${rest} s`;
  return rest === 0 ? `${minutes} min` : `${minutes} min ${rest} s`;
}

export function formatPoint(point: { lat: number; lon: number } | null | undefined): string {
  return point ? `${point.lat.toFixed(5)}, ${point.lon.toFixed(5)}` : NO_DATA;
}
