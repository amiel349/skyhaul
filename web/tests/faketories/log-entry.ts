import type { CommandLogEntry, MissionEventLogEntry } from "../../src/api/types";

export const logEntryFaketory = {
  /** One row of the command log (GET /commands): a command that was sent and not answered yet. */
  command(over: Partial<CommandLogEntry> = {}): CommandLogEntry {
    return {
      id: "00000000-0000-4000-8000-0000000000c1",
      drone_id: "d1",
      namespace: "default",
      mission_id: null,
      type: "ARM",
      status: "SENT",
      correlation_id: "00000000-0000-4000-8000-0000000000e1",
      nack_reason: null,
      nack_detail: null,
      late: false,
      requested_by: "00000000-0000-4000-8000-000000000001",
      created_at: "2026-01-01T00:00:00Z",
      sent_at: "2026-01-01T00:00:01Z",
      replied_at: null,
      duration_ms: null,
      ...over,
    };
  },
  /** One row of the mission event log (GET /mission-events). */
  event(over: Partial<Omit<MissionEventLogEntry, "data">> & { data?: Record<string, unknown> } = {}): MissionEventLogEntry {
    // The generated type of `data` is Record<string, never> (an object schema with no listed fields), which
    // cannot hold the small fixed shapes the server really sends: the cast is the one place that says so.
    const data = (over.data ?? {}) as Record<string, never>;
    return {
      id: 1,
      mission_id: "00000000-0000-4000-8000-0000000000b1",
      mission_name: null,
      drone_id: "d1",
      namespace: "default",
      ts: "2026-01-01T00:00:00Z",
      kind: "created",
      ...over,
      data,
    };
  },
};
