import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { axeViolations, THEMES, useTheme } from "../../tests/axe";
import { chatFaketory, commandFaketory } from "../../tests/faketories";
import { renderComponent } from "../../tests/render";
import { fakeSocket } from "../../tests/fake-socket";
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

    await expect.element(page.getByRole("button", { name: "Confirm ending the patrol and redirecting" })).toBeEnabled();
    expect(page.getByTestId("chat-proposal-drone").elements()).toHaveLength(1);
    const steps = page.getByRole("listitem");
    await expect.element(steps.nth(0)).toMatchTextContent("End the patrol and return home.");
    await expect.element(steps.nth(1)).toMatchTextContent("Fly to Azrieli Towers.");
  });

  it("does not label a multi-aircraft proposal as a redirect", async () => {
    const abort = chatFaketory.step({ operation: "abort_return_home" });
    const flight = chatFaketory.step({ drone_id: "sbaaaaaaaaaa-d002" });
    await renderComponent(ChatProposal, {
      props: { proposal: chatFaketory.proposal({ steps: [abort, flight] }), consumed: false, busy: false },
    });

    await expect.element(page.getByRole("button", { name: "Confirm 2 steps" })).toBeEnabled();
    await expect.element(page.getByTestId("chat-proposal-drone")).toHaveLength(2);
  });

  it("requests confirmation only when the visitor clicks Confirm", async () => {
    const view = await renderComponent(ChatProposal, {
      props: { proposal: chatFaketory.proposal(), consumed: false, busy: false },
    });
    expect(view.emitted().confirm).toBeUndefined();

    await userEvent.click(page.getByRole("button", { name: /^Confirm / }));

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

    const chips = page.getByTestId("chat-proposal-result");
    await expect.element(chips.nth(0)).toHaveAttribute("data-state", "ACCEPTED");
    await expect.element(chips.nth(0)).toHaveTextContent("Request accepted by Fleet");
    await expect.element(chips.nth(1)).toHaveAttribute("data-state", "FAILED");
    await expect.element(page.getByText("The fleet API denied this step.")).toBeInTheDocument();
  });

  it.each([
    ["INVALID_STATE", "<b>already armed</b>", /Invalid flight state <b>already armed<\/b>/],
    ["INJECTED", "NACK_NEXT", /Demo fault rejected this command/],
  ] as const)("shows an uncertain launch with its confirmed command's %s refusal", async (reason, detail, expected) => {
    const step = chatFaketory.step({ operation: "create_and_start_mission" });
    const proposal = chatFaketory.proposal({ steps: [step] });
    const command = commandFaketory.build({
      drone_id: step.drone_id, type: "ARM", status: "NACKED", nack_reason: reason, nack_detail: detail,
    });
    const result = chatFaketory.confirmed({
      text: "Stopped at the first failed step.",
      accepted: [],
      failed: chatFaketory.failed({ step, command_ids: [command.id], uncertain: true, reason: "Check the fleet." }),
    });
    await renderComponent(ChatProposal, {
      props: { proposal, result, consumed: true, busy: false },
      user: { role: "dispatcher" },
      realtime: true,
    });

    fakeSocket.push("command.updated", command);

    await expect.element(page.getByTestId("chat-proposal-result")).toHaveAttribute("data-state", "UNCERTAIN");
    await expect.element(page.getByText("Check the fleet.")).toBeInTheDocument();
    await userEvent.click(page.getByRole("button", { name: "Command details" }));
    await expect.element(page.getByText("Arm · Rejected", { exact: true })).toBeVisible();
    await expect.element(page.getByText("· ARM · NACKED", { exact: true })).toBeVisible();
    await expect.element(page.getByText(expected)).toBeInTheDocument();
  });

  it("shows the time of a step, and each stop and the total of a mission", async () => {
    const flight = chatFaketory.step({ eta_s: 240 });
    const mission = chatFaketory.step({
      operation: "create_and_start_mission",
      description: "Fly the route.",
      eta_s: 600,
      stop_eta_s: [120, 600],
    });

    await renderComponent(ChatProposal, {
      props: { proposal: chatFaketory.proposal({ steps: [flight, mission] }), consumed: false, busy: false },
    });

    await expect.element(page.getByText("About 4 min", { exact: true })).toBeInTheDocument();
    await expect.element(page.getByText(/Stop 1: about 2 min\. Stop 2: about 10 min\. Total: about 10 min/)).toBeInTheDocument();
  });

  it("shows no time for a step without an estimate", async () => {
    await renderComponent(ChatProposal, {
      props: { proposal: chatFaketory.proposal(), consumed: false, busy: false },
    });

    await expect.element(page.getByText(/About|Under 1 min/)).not.toBeInTheDocument();
  });

  it("warns about the battery and keeps Confirm enabled", async () => {
    const proposal = chatFaketory.proposal({ warning: "Battery may not last the trip" });

    await renderComponent(ChatProposal, { props: { proposal, consumed: false, busy: false } });

    await expect.element(page.getByTestId("chat-proposal-warning")).toHaveTextContent("Battery may not last the trip");
    await expect.element(page.getByRole("button", { name: /^Confirm / })).toBeEnabled();
  });

  it("shows each step as drone, action and time", async () => {
    const step = chatFaketory.step({ operation: "return_home", description: "Return Courier 1 home.", eta_s: 240 });

    await renderComponent(ChatProposal, {
      props: { proposal: chatFaketory.proposal({ steps: [step] }), consumed: false, busy: false },
    });

    await expect.element(page.getByTestId("chat-proposal-drone")).toHaveTextContent("d001");
    await expect.element(page.getByTestId("chat-proposal-step")).toMatchTextContent(/Return Courier 1 home.*About 4 min/);
  });

  it("marks a step the failure skipped", async () => {
    const proposal = reviewPatrol();
    const result = chatFaketory.confirmed({
      accepted: [], failed: chatFaketory.failed({ step: proposal.steps[0] }),
    });

    await renderComponent(ChatProposal, { props: { proposal, result, consumed: true, busy: false } });

    await expect.element(page.getByTestId("chat-proposal-result").nth(1)).toHaveAttribute("data-state", "SKIPPED");
  });

  it("shows model text with markup as plain text", async () => {
    const proposal = chatFaketory.proposal({ text: "<b>Review</b>", steps: [chatFaketory.step({ description: "<i>Fly</i>" })] });

    await renderComponent(ChatProposal, { props: { proposal, consumed: false, busy: false } });

    await expect.element(page.getByRole("listitem").filter({ hasText: "<i>Fly</i>" })).toBeInTheDocument();
    await expect.element(page.getByText("<b>Review</b>")).toBeInTheDocument();
  });

  it.each(THEMES)("has no accessibility violations before and after confirming in the %s theme", async (theme) => {
    useTheme(theme);
    const proposal = reviewPatrol();
    proposal.warning = "Battery may not last the trip";
    const view = await renderComponent(ChatProposal, { props: { proposal, consumed: false, busy: false } });
    expect(await axeViolations()).toEqual([]);

    await view.rerender({
      proposal, consumed: true, busy: false,
      result: chatFaketory.confirmed({ accepted: [chatFaketory.accepted({ step: proposal.steps[0] })], failed: chatFaketory.failed({ step: proposal.steps[1] }) }),
    });
    expect(await axeViolations()).toEqual([]);
  });

  it("shows the actions v2 steps with the stop times of a planned mission it starts", async () => {
    const steps = [
      chatFaketory.step({ operation: "set_speed", description: "Set the cruise speed of Courier 1 to 6 m/s." }),
      chatFaketory.step({ operation: "takeoff", description: "Arm and take off Courier 2 and hover at 40 m." }),
      chatFaketory.step({
        operation: "start_mission", description: "Launch Courier 3 on its planned mission (2 stops).",
        eta_s: 300, stop_eta_s: [120, 300],
      }),
    ];

    await renderComponent(ChatProposal, {
      props: { proposal: chatFaketory.proposal({ steps }), consumed: false, busy: false },
    });

    const items = page.getByRole("listitem");
    await expect.element(items.nth(0)).toMatchTextContent("Set the cruise speed of Courier 1 to 6 m/s.");
    await expect.element(items.nth(1)).toMatchTextContent("Arm and take off Courier 2 and hover at 40 m.");
    await expect.element(items.nth(2)).toMatchTextContent(/planned mission \(2 stops\).*Stop 1: about 2 min.*Total: about 5 min/);
  });
});
