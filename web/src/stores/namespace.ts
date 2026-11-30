/** A drone's namespace is the part of its id before the first "-" (`<namespace>-dNNN`). */
export const namespaceOf = (droneId: string): string => droneId.split("-", 1)[0] ?? droneId;

/**
 * Sandbox runs that are over. A namespace is never reused, so anything that still arrives for one
 * (a late event, an old answer) is dropped.
 */
export function retiredNamespaces() {
  const retired = new Set<string>();
  return {
    retire: (namespace: string): void => void retired.add(namespace),
    holds: (droneId: string): boolean => retired.has(namespaceOf(droneId)),
    clear: (): void => retired.clear(),
  };
}
