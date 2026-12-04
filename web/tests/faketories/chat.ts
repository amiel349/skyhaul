import type { components } from "@contracts/api/copilot-api.v1";

type Schemas = components["schemas"];

export const chatFaketory = {
  text(over: Partial<Schemas["TextReply"]> = {}): Schemas["TextReply"] {
    return { kind: "text", text: "Your drone is landed.", ...over };
  },
  step(over: Partial<Schemas["Step"]> = {}): Schemas["Step"] {
    return { operation: "goto", drone_id: "sbaaaaaaaaaa-d001", description: "Fly to Azrieli Towers.", ...over };
  },
  proposal(over: Partial<Schemas["Proposal"]> = {}): Schemas["Proposal"] {
    return {
      kind: "proposal",
      text: "Review the flight.",
      proposal_id: "00000000-0000-4000-8000-000000000001",
      expires_at: new Date(Date.now() + 60_000).toISOString(),
      steps: [this.step()],
      ...over,
    };
  },
  accepted(over: Partial<Schemas["AcceptedStep"]> = {}): Schemas["AcceptedStep"] {
    return { step: this.step(), status: "accepted", command_ids: ["00000000-0000-4000-8000-000000000002"], ...over };
  },
  failed(over: Partial<Schemas["FailedStep"]> = {}): Schemas["FailedStep"] {
    return { step: this.step(), status: "failed", reason: "The fleet API denied this step.", ...over };
  },
  confirmed(over: Partial<Schemas["ConfirmReply"]> = {}): Schemas["ConfirmReply"] {
    return { text: "The fleet API accepted the proposal.", accepted: [this.accepted()], ...over };
  },
};
