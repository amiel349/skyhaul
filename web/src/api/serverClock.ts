// The server's clock as this browser can know it, from the Date header of every API answer. A
// timestamp the server sets (such as idle_expires_at) must be compared with this, not with the
// local clock, which may be minutes off.

let offsetMs = 0;

/** The Date header drops the milliseconds: on average the true time is half a second later. */
const HALF_SECOND_MS = 500;

export function noteServerDate(response: Response): void {
  const serverMs = Date.parse(response.headers.get("Date") ?? "");
  if (!Number.isNaN(serverMs)) offsetMs = serverMs + HALF_SECOND_MS - Date.now();
}

/** Now on the server's clock; the local clock until an answer carried a Date header. */
export const serverNow = (): number => Date.now() + offsetMs;

export function resetServerClock(): void {
  offsetMs = 0;
}
