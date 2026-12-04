import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { chatFaketory, commandFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { useCommandsStore } from "../stores/commands";
import ChatProposal from "./ChatProposal.vue";

function reviewPatrol() {
  const abort = chatFaketory.step({ operation: "abort_return_home", description: "End the patrol and return home." });
  const flight = chatFaketory.step();
  return chatFaketory.proposal({ steps: [abort, flight] });
}

describe("ChatProposal", () => {
  it("shows the ordered steps including the patrol interruption before confirming", async () => {
    const proposal = reviewPatrol();
    await renderComponent(ChatProposal, { props: { proposal, consumed: false, busy: false } });

    const steps = page.getByRole("listitem");
    await expect.element(steps.nth(0)).toHaveTextContent("End the patrol and return home.");
    await expect.element(steps.nth(1)).toHaveTextContent("Fly to Azrieli Towers.");
  });

  it("requests confirmation only when the visitor clicks Confirm", async () => {
    const view = await renderComponent(ChatProposal, {
      props: { proposal: chatFaketory.proposal(), consumed: false, busy: false },
    });
    expect(view.emitted().confirm).toBeUndefined();

    await userEvent.click(page.getByRole("button", { name: "Confirm" }));

    expect(view.emitted().confirm).toHaveLength(1);
  });

  it("distinguishes an accepted step from the step that failed", async () => {
    const proposal = reviewPatrol();
    const result = chatFaketory.confirmed({
      text: "Stopped at the first failed step.",
      accepted: [chatFaketory.accepted({ step: proposal.steps[0] })],
      failed: chatFaketory.failed({ step: proposal.steps[1] }),
    });

    await renderComponent(ChatProposal, { props: { proposal, result, consumed: true, busy: false } });

    await expect.element(page.getByText("Accepted by Fleet")).toBeInTheDocument();
    await expect.element(page.getByText(/Step failed · The fleet API denied this step/)).toBeInTheDocument();
  });

  it("shows an uncertain launch with its confirmed command's eventual NACK", async () => {
    const step = chatFaketory.step({ operation: "create_and_start_mission" });
    const proposal = chatFaketory.proposal({ steps: [step] });
    const command = commandFaketory.build({
      drone_id: step.drone_id, type: "ARM", status: "NACKED", nack_reason: "INVALID_STATE", nack_detail: "<b>already armed</b>",
    });
    const result = chatFaketory.confirmed({
      text: "Stopped at the first failed step.",
      accepted: [],
      failed: chatFaketory.failed({ step, command_ids: [command.id], uncertain: true, reason: "Check the fleet." }),
    });
    const view = await renderComponent(ChatProposal, { props: { proposal, result, consumed: true, busy: false } });

    useCommandsStore(view.pinia).applyUpdate(command);

    await expect.element(page.getByText("Dispatch uncertain · Check the fleet.")).toBeInTheDocument();
    await expect.element(page.getByText("ARM · NACKED")).toBeInTheDocument();
    await expect.element(page.getByText(/INVALID_STATE <b>already armed<\/b>/)).toBeInTheDocument();
  });
});
