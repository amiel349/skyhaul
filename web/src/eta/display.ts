// How a time to destination reads on screen, and when it may change (docs/product/m5c-skyhaulai-v2.md, section H).

/** The shown number changes at most this often, so it does not jitter with every telemetry message. */
export const REFRESH_MS = 15_000;
/** Under this many seconds the drone is "arriving". */
export const ARRIVING_S = 15;
/** The trip is late when the time since the first estimate is this many times that estimate. */
export const DELAYED_RATIO = 1.5;

/** A track nobody read for this long is over (the trip ended, or the page was not open): the next one starts afresh. */
export const STALE_MS = 3 * REFRESH_MS;

export const UNKNOWN = "unknown";
export const DELAYED = "delayed";

/** "arriving", "under 1 min" or "about N min". */
export function formatEta(seconds: number): string {
  if (seconds < ARRIVING_S) return "arriving";
  if (seconds < 60) return "under 1 min";
  return `about ${Math.round(seconds / 60)} min`;
}

/** What is kept per target between two telemetry messages. */
export interface Track {
  key: string;
  /** The first estimate for this target, and when it was made. */
  firstS: number;
  firstAt: number;
  /** The estimate on screen and when it was taken. */
  shownS: number;
  shownAt: number;
  delayed: boolean;
  /** When the track was last read. */
  seenAt: number;
}

/**
 * The track after a new estimate. A new target starts a track; the same target keeps its first estimate
 * and takes the new number only when REFRESH_MS has passed since the last one.
 */
export function advance(previous: Track | undefined, key: string, etaS: number, nowMs: number): Track {
  if (!previous || previous.key !== key || nowMs - previous.seenAt > STALE_MS) {
    return { key, firstS: etaS, firstAt: nowMs, shownS: etaS, shownAt: nowMs, delayed: false, seenAt: nowMs };
  }
  if (nowMs - previous.shownAt < REFRESH_MS) return { ...previous, seenAt: nowMs };
  const elapsedS = (nowMs - previous.firstAt) / 1000;
  return { ...previous, shownS: etaS, shownAt: nowMs, seenAt: nowMs, delayed: elapsedS > DELAYED_RATIO * previous.firstS };
}

export const trackText = (track: Track): string => (track.delayed ? DELAYED : formatEta(track.shownS));

/** On a confirmation card the number is a plan, not a countdown: "About 4 min", "Under 1 min". */
export function formatPlanned(seconds: number): string {
  if (seconds < 60) return "Under 1 min";
  return `About ${Math.round(seconds / 60)} min`;
}
