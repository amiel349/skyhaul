// The runner behind the bulk actions of the full pages (Alerts, Fleet): one call per id, in order.

/** What one call answered. `rateLimited` is the server's 429; `retryAfterS` its Retry-After. */
export type Step = { ok: true } | { ok: false; message: string; rateLimited?: boolean; retryAfterS?: number };

export interface BulkOutcome {
  /** The ids that went through (the page deselects these; the others stay selected for another try). */
  done: string[];
  /** The sentence to show. */
  text: string;
  failed: boolean;
}

/**
 * Run `step` once per id, in order. Other errors are collected and the run goes on; a 429 stops it (the
 * rest would only be refused too).
 *
 * @param past  "Removed": starts the summary ("Removed 2 of 3 drones.")
 * @param verb  "remove": used in "Could not remove 1: reason."
 * @param noun  singular noun of one item, "drone"
 */
export async function runBulk(
  past: string,
  verb: string,
  noun: string,
  ids: string[],
  step: (id: string) => Promise<Step>,
): Promise<BulkOutcome> {
  const plural = (count: number): string => (count === 1 ? noun : `${noun}s`);
  const done: string[] = [];
  const reasons = new Set<string>();
  let failed = 0;
  let limit: { retryAfterS?: number } | null = null;
  for (const id of ids) {
    const result = await step(id);
    if (result.ok) {
      done.push(id);
    } else if (result.rateLimited) {
      limit = { retryAfterS: result.retryAfterS };
      break;
    } else {
      failed += 1;
      reasons.add(result.message);
    }
  }
  if (failed === 0 && !limit) return { done, text: `${past} ${done.length} ${plural(done.length)}.`, failed: false };
  let text = `${past} ${done.length} of ${ids.length} ${plural(ids.length)}.`;
  if (failed > 0) text += ` Could not ${verb} ${failed}: ${[...reasons].join("; ")}.`;
  if (limit) {
    const skipped = ids.length - done.length - failed;
    const wait = limit.retryAfterS ? `Wait ${limit.retryAfterS} s.` : "Try again shortly.";
    text += ` Stopped at the rate limit: ${skipped} not attempted. ${wait}`;
  }
  return { done, text, failed: true };
}
