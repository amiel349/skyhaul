// Turns the missions store's answer to remove() into a step of the shared bulk runner.
import type { Step } from "../components/bulkRun";
import type { RemoveResult } from "../stores/missions";

const TOO_MANY = /^Too many requests(?:, wait(?: (\d+) s)?)?$/;

/**
 * The store words a 429 as "Too many requests, wait 12 s" (or without the wait). The runner needs it as
 * `rateLimited`, so that it stops at the first one instead of sending the rest.
 */
export function removeStep(result: RemoveResult): Step {
  if (result.ok) return { ok: true };
  const limited = TOO_MANY.exec(result.message);
  if (!limited) return { ok: false, message: result.message };
  return { ok: false, message: result.message, rateLimited: true, retryAfterS: limited[1] ? Number(limited[1]) : undefined };
}
