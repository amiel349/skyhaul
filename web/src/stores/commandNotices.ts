// Pop-ups for commands the dispatcher might miss (#281). An accepted command says nothing: its result
// shows where it was sent. A direct command that is refused or never answered, while the dispatcher is
// looking at another drone, gets a toast and a bell event. An AI chat request gets one summary.
import type { components } from "@contracts/api/copilot-api.v1";
import { defineStore } from "pinia";
import { watch } from "vue";
import { serverNow } from "../api/serverClock";
import type { Command, CommandStatus } from "../api/types";
import { commandLabel, rejectionReason } from "../commands/outcome";
import { useAuthStore } from "./auth";
import { useCommandsStore } from "./commands";
import { useFleetStore } from "./fleet";
import { useFlightOutcomesStore } from "./flightOutcomes";
import { useSelectionStore } from "./selection";

type ConfirmReply = components["schemas"]["ConfirmReply"];
type Operation = components["schemas"]["Step"]["operation"];

const OPERATION_LABEL: Record<Operation, string> = {
  goto: "Go to",
  return_home: "Return home",
  land: "Land",
  takeoff: "Take off",
  set_speed: "Set speed",
  create_mission: "Mission",
  create_and_start_mission: "Mission start",
  start_mission: "Mission start",
  abort_return_home: "Abort and return home",
};

const WAITING: readonly CommandStatus[] = ["PENDING", "SENT"];
const FAILED: readonly CommandStatus[] = ["NACKED", "TIMED_OUT"];

type DroneResult = "waiting" | "done" | "refused" | "no answer" | "not sent";

/** One drone's part of a chat request: its worst answer, or waiting while any command has none. */
function droneResult(commands: readonly (Command | undefined)[]): { result: DroneResult; refusal?: Command } {
  if (commands.some((command) => !command || WAITING.includes(command.status))) return { result: "waiting" };
  const refusal = commands.find((command) => command?.status === "NACKED");
  if (refusal) return { result: "refused", refusal };
  if (commands.some((command) => command?.status === "TIMED_OUT")) return { result: "no answer" };
  if (commands.some((command) => command?.status === "FAILED")) return { result: "not sent" };
  return { result: "done" };
}

const reasonOf = (command: Command): string => rejectionReason(command.nack_reason);
const plural = (count: number): string => `${count} drone${count === 1 ? "" : "s"}`;
const nowIso = (): string => new Date(serverNow()).toISOString();

interface ChatBatch {
  id: string;
  label: string;
  /** Command ids per drone, in step order. */
  drones: Map<string, string[]>;
}

export const useCommandNoticesStore = defineStore("commandNotices", () => {
  const auth = useAuthStore();
  /** Chat requests whose commands are not all answered yet. */
  let batches: ChatBatch[] = [];
  /** Chat confirms in flight: a failure seen now may belong to one, so it waits for the reply. */
  let confirming = 0;
  let held: Command[] = [];

  watch(() => auth.user?.id, () => {
    batches = [];
    held = [];
    confirming = 0;
  }, { flush: "sync" });

  const nameOf = (id: string): string => useFleetStore().drones.get(id)?.name ?? id;
  const inBatch = (id: string): boolean => batches.some((batch) => [...batch.drones.values()].some((ids) => ids.includes(id)));

  function single(command: Command): void {
    if (useSelectionStore().selectedId === command.drone_id) return;
    const label = commandLabel(command.type);
    const name = nameOf(command.drone_id);
    const refused = command.status === "NACKED";
    useFlightOutcomesStore().notice({
      // One event per request: a Fly to's three steps share the correlation id.
      id: `command:${command.correlation_id}`,
      kind: refused ? "REFUSED" : "NO_ANSWER",
      droneId: command.drone_id,
      at: command.replied_at ?? nowIso(),
      text: refused ? `${label} refused by ${name}: ${reasonOf(command)}` : `${label} got no answer from ${name}`,
    });
  }

  function settle(batch: ChatBatch): boolean {
    const commands = useCommandsStore();
    const results = [...batch.drones].map(([droneId, ids]) => {
      const rows = commands.forDrone(droneId);
      return { droneId, ...droneResult(ids.map((id) => rows.find((row) => row.id === id))) };
    });
    if (results.some(({ result }) => result === "waiting")) return false;
    const failed = results.filter(({ result }) => result !== "done");
    const [first] = failed;
    if (!first) return true;
    const counts = (["done", "refused", "no answer", "not sent"] as const)
      .map((result) => [result, results.filter((item) => item.result === result).length] as const)
      .filter(([result, count]) => result === "done" || count > 0)
      .map(([result, count]) => `${count} ${result === "no answer" ? "got no answer" : result}`);
    useFlightOutcomesStore().notice({
      id: `chat:${batch.id}`,
      kind: "CHAT",
      droneId: first.droneId,
      at: nowIso(),
      text: `${batch.label} sent to ${plural(results.length)}: ${counts.join(", ")}`,
      details: failed.map(({ droneId, result, refusal }) =>
        `${nameOf(droneId)}: ${result}${refusal ? `, ${reasonOf(refusal)}` : ""}`),
    });
    return true;
  }

  function settleAll(): void {
    batches = batches.filter((batch) => !settle(batch));
  }

  /**
   * A command changed. `before` is its status before this update (undefined when it was not known);
   * `live` marks a socket event. Loading old commands from history (not live, not known) says nothing.
   */
  function observe(command: Command, before: CommandStatus | undefined, live: boolean): void {
    // A chat batch's own ids already make the command ours.
    if (inBatch(command.id)) {
      settleAll();
      return;
    }
    if (command.requested_by !== auth.user?.id) return;
    const fresh = before === undefined ? live : WAITING.includes(before);
    if (!fresh || command.mission_id !== null || !FAILED.includes(command.status)) return;
    if (confirming > 0) held.push(command);
    else single(command);
  }

  /**
   * If the confirm itself fails (no reply), the web cannot know which commands were the chat's:
   * the failures it held then pop up one by one, the only fallback without a server change.
   */
  function chatStarted(): void {
    confirming += 1;
  }

  /** The chat confirm is over: its commands become a batch, and failures it was holding are judged. */
  function chatFinished(proposalId: string, reply: ConfirmReply | undefined): void {
    confirming = Math.max(0, confirming - 1);
    if (reply) {
      const steps = reply.failed ? [...reply.accepted, reply.failed] : reply.accepted;
      const drones = new Map<string, string[]>();
      for (const { step, command_ids: ids, mission_id: missionId } of steps) {
        // A mission's own commands: its outcome (Mission failed) already reports them.
        if (!ids?.length || missionId) continue;
        drones.set(step.drone_id, [...(drones.get(step.drone_id) ?? []), ...ids]);
      }
      const operations = new Set(steps.map(({ step }) => step.operation));
      const [only] = operations;
      const label = operations.size === 1 && only && OPERATION_LABEL[only] ? OPERATION_LABEL[only] : "Commands";
      if (drones.size) batches = [...batches, { id: proposalId, label, drones }];
    }
    if (confirming > 0) return;
    const waiting = held;
    held = [];
    for (const command of waiting) if (!inBatch(command.id)) single(command);
    settleAll();
  }

  return { observe, chatStarted, chatFinished };
});
