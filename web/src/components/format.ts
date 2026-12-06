/** Text shown when a value has not arrived yet. Never "null" and never a made-up 0. */
export const NO_DATA = "No data";

/** `2026-01-01 00:00:10 UTC`, so the text does not depend on the browser's locale or zone. */
export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return NO_DATA;
  const time = Date.parse(iso);
  if (Number.isNaN(time)) return NO_DATA;
  return `${new Date(time).toISOString().slice(0, 19).replace("T", " ")} UTC`;
}

/** `12 s ago`, `5 min ago`, `3 h ago`, `2 d ago`. A time ahead of `nowMs` is "just now". */
export function formatAgo(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return NO_DATA;
  const time = Date.parse(iso);
  if (Number.isNaN(time)) return NO_DATA;
  const seconds = Math.floor((nowMs - time) / 1000);
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds} s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return `${Math.floor(hours / 24)} d ago`;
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
