import type { Sandbox } from "../../src/api/types";

/** A namespace as the server makes them: `sb` plus 10 base32 characters. */
const namespace = (n: number): string => `sbaaaaaaaaa${"bcdefghij".charAt(n % 9)}`;

export const sandboxFaketory = {
  namespace,
  build(over: Partial<Sandbox> = {}): Sandbox {
    const ns = over.namespace ?? namespace(0);
    const droneCount = over.drone_count ?? 5;
    return {
      namespace: ns,
      state: "RUNNING",
      drone_count: droneCount,
      drone_ids: Array.from({ length: droneCount }, (_, i) => `${ns}-d${String(i + 1).padStart(3, "0")}`),
      patrols: true,
      idle_expires_at: null,
      error: null,
      ...over,
    };
  },
};
