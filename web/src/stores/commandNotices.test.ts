import { createPinia, disposePinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { Command } from "../api/types";
import { chatFaketory, commandFaketory, userFaketory } from "../../tests/faketories";
import { useAuthStore } from "./auth";
import { useCommandNoticesStore } from "./commandNotices";
import { useCommandsStore } from "./commands";
import { useFlightOutcomesStore } from "./flightOutcomes";
import { useSelectionStore } from "./selection";

const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const sent = (n: number, over: Partial<Command> = {}) =>
  commandFaketory.build({ id: uuid(n), correlation_id: uuid(100 + n), type: "LAND", ...over });
const refused = { status: "NACKED", nack_reason: "BATTERY_TOO_LOW", replied_at: "2026-01-01T00:00:05Z" } as const;
let pinia: ReturnType<typeof createPinia>;

function signIn() {
  pinia = createPinia();
  setActivePinia(pinia);
  useAuthStore().user = userFaketory.build({ role: "dispatcher" });
  return { commands: useCommandsStore(), notices: useCommandNoticesStore(), bell: useFlightOutcomesStore() };
}

beforeEach(() => sessionStorage.clear());
afterEach(() => disposePinia(pinia));

describe("command notices", () => {
  it("says nothing for an accepted command and nothing for a refusal on the selected drone", () => {
    const { commands, bell } = signIn();
    useSelectionStore().select("d2");
    commands.applyUpdate(sent(1));
    commands.applyUpdate(sent(2, { drone_id: "d2" }));

    commands.applyUpdate(sent(1, { status: "ACKED" }), true);
    commands.applyUpdate(sent(2, { drone_id: "d2", ...refused }), true);

    expect(bell.recent).toHaveLength(0);
    expect(bell.toast).toBeUndefined();
  });

  it("pops up a refusal on a drone that is not selected, once, with the reason", () => {
    const { commands, bell } = signIn();
    commands.applyUpdate(sent(1));

    commands.applyUpdate(sent(1, refused), true);
    commands.applyUpdate(sent(1, { ...refused, late: true }), true);

    expect(bell.recent).toHaveLength(1);
    expect(bell.toast).toMatchObject({ kind: "REFUSED", droneId: "d1", text: "Land refused by d1: Battery too low" });
  });

  it("pops up a command that got no answer", () => {
    const { commands, bell } = signIn();
    commands.applyUpdate(sent(1));

    commands.applyUpdate(sent(1, { status: "TIMED_OUT" }), true);

    expect(bell.toast).toMatchObject({ kind: "NO_ANSWER", text: "Land got no answer from d1" });
  });

  it("gives a Fly to one pop-up for all of its refused steps", () => {
    const { commands, bell } = signIn();
    const steps = (["ARM", "TAKEOFF", "GOTO"] as const).map((type, n) => sent(n + 1, { type, correlation_id: uuid(99) }));
    for (const step of steps) commands.applyUpdate(step);

    for (const step of steps) commands.applyUpdate({ ...step, ...refused }, true);

    expect(bell.recent.map(({ text }) => text)).toEqual(["Arm refused by d1: Battery too low"]);
  });

  it("ignores history, mission commands and other people's commands", () => {
    const { commands, notices, bell } = signIn();
    commands.applyUpdate(sent(1, refused));
    commands.applyUpdate(sent(2, { ...refused, mission_id: uuid(50) }), true);
    notices.chatStarted();
    notices.chatFinished("p1", chatFaketory.confirmed({ accepted: [chatFaketory.accepted({
      step: chatFaketory.step({ operation: "start_mission", drone_id: "d1" }), command_ids: [uuid(4)], mission_id: uuid(51),
    })] }));
    commands.applyUpdate(sent(4, { ...refused, mission_id: uuid(51) }), true);

    commands.applyUpdate(sent(3, { ...refused, requested_by: uuid(77) }), true);

    expect(bell.recent).toHaveLength(0);
  });

  it("sums up a chat request once every drone answered, counting a refusal that beat the reply", () => {
    const { commands, notices, bell } = signIn();
    const reply = chatFaketory.confirmed({
      accepted: [1, 2, 3].map((n) => chatFaketory.accepted({
        step: chatFaketory.step({ operation: "land", drone_id: `d${n}` }),
        command_ids: [uuid(n)],
      })),
    });
    notices.chatStarted();
    commands.applyUpdate(sent(1, { drone_id: "d1", ...refused }), true);
    notices.chatFinished("p1", reply);
    commands.applyUpdate(sent(2, { drone_id: "d2", status: "ACKED" }), true);
    expect(bell.recent).toHaveLength(0);

    commands.applyUpdate(sent(3, { drone_id: "d3", status: "ACKED" }), true);

    expect(bell.recent).toEqual([expect.objectContaining({
      kind: "CHAT",
      droneId: "d1",
      text: "Land sent to 3 drones: 2 done, 1 refused",
      details: ["d1: refused, Battery too low"],
    })]);
  });

  it("says nothing when every command of a chat request was accepted", () => {
    const { commands, notices, bell } = signIn();
    notices.chatStarted();
    commands.applyUpdate(sent(1, { status: "ACKED" }), true);
    notices.chatFinished("p1", chatFaketory.confirmed({ accepted: [chatFaketory.accepted({
      step: chatFaketory.step({ drone_id: "d1" }), command_ids: [uuid(1), uuid(2)],
    })] }));

    commands.applyUpdate(sent(2, { status: "ACKED" }), true);

    expect(bell.recent).toHaveLength(0);
  });
});
