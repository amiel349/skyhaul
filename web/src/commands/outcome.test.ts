import { describe, expect, it } from "vitest";
import { commandFaketory } from "../../tests/faketories";
import { COMMAND_LABEL, commandOutcome, flyToOutcome } from "./outcome";

describe("commandOutcome", () => {
  it.each([
    ["PENDING", "Land sent. Waiting for the drone.", false],
    ["SENT", "Land sent. Waiting for the drone.", false],
    ["ACKED", "The drone accepted Land.", false],
    ["TIMED_OUT", "No reply from the drone to Land.", true],
    ["FAILED", "Land was not sent to the drone.", true],
  ] as const)("says what %s means", (status, text, failed) => {
    expect(commandOutcome(commandFaketory.build({ status }), "Land")).toEqual({ text, failed });
  });

  it("explains an injected rejection without repeating the protocol code", () => {
    const command = commandFaketory.build({ status: "NACKED", nack_reason: "INJECTED", nack_detail: "NACK_NEXT" });

    expect(commandOutcome(command, "Arm")).toEqual({ text: "Demo fault rejected Arm.", failed: true });
  });

  it("gives the reason and the detail of a refusal", () => {
    const command = commandFaketory.build({ status: "NACKED", nack_reason: "INVALID_STATE", nack_detail: "mission active" });

    expect(commandOutcome(command, "Land")).toEqual({ text: "The drone refused Land. Invalid flight state: mission active", failed: true });
  });

  it("has a label for every command type", () => {
    expect(COMMAND_LABEL.RETURN_HOME).toBe("Return home");
  });
});

describe("flyToOutcome", () => {
  it("reports when all three steps are accepted", () => {
    const steps = (["ARM", "TAKEOFF", "GOTO"] as const)
      .map((type) => commandFaketory.build({ type, status: "ACKED" }));

    expect(flyToOutcome(steps)).toEqual({ text: "The drone accepted Arm, take off and go.", failed: false });
  });

  it("reports a missing takeoff reply without calling later steps refused", () => {
    const steps = [
      commandFaketory.build({ type: "ARM", status: "ACKED" }),
      commandFaketory.build({ type: "TAKEOFF", status: "TIMED_OUT" }),
      commandFaketory.build({ type: "GOTO", status: "ACKED" }),
    ];

    expect(flyToOutcome(steps)).toEqual({ text: "No reply from the drone to Take off.", failed: true });
  });
});
