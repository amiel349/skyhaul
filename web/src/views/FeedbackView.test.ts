import { page, userEvent } from "vitest/browser";
import { describe, expect, it, vi } from "vitest";
import { feedbackFaketory, missionFaketory } from "../../tests/faketories";
import { fakeDb } from "../../tests/fake-db";
import { feedbackEndpoints } from "../../tests/fake-endpoints";
import { renderComponent } from "../../tests/render";
import { worker } from "../../tests/worker";
import { fake as socket } from "../../tests/fake-socket";
import { useFlightOutcomesStore } from "../stores/flightOutcomes";
import FeedbackView from "./FeedbackView.vue";

vi.mock("../realtime/socket", async () => await import("../../tests/fake-socket"));

const render = () => renderComponent(FeedbackView, { route: "/feedback", user: { role: "admin" } });
const list = () => page.getByRole("list", { name: "Feedback, newest first" });

describe("FeedbackView", () => {
  it("lists the feedback newest first, with each message as plain text", async () => {
    fakeDb.feedback.add(
      feedbackFaketory.build({ created_at: "2026-01-01T00:00:00Z", message: "Older one" }),
      feedbackFaketory.build({ created_at: "2026-01-02T00:00:00Z", message: "<b>Newer</b> one", rating: 5 }),
    );

    await render();

    const rows = list().getByRole("listitem");
    await expect.element(rows.nth(0)).toMatchTextContent("<b>Newer</b> one");
    await expect.element(rows.nth(0)).toMatchTextContent("5 / 5");
    await expect.element(rows.nth(1)).toMatchTextContent("Older one");
  });

  it("deletes a feedback after the admin confirms", async () => {
    fakeDb.feedback.add(feedbackFaketory.build({ message: "Delete me" }));
    await render();
    await expect.element(page.getByText("Delete me")).toBeInTheDocument();

    await userEvent.click(page.getByRole("button", { name: /More actions for the feedback/ }));
    await userEvent.click(page.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(page.getByRole("button", { name: "Delete", exact: true }));

    await expect.element(page.getByText("Delete me")).not.toBeInTheDocument();
    expect(fakeDb.feedback.items).toEqual([]);
  });

  it("reads the list again when the feedback was already deleted elsewhere", async () => {
    const gone = feedbackFaketory.build({ message: "Deleted elsewhere" });
    fakeDb.feedback.add(gone);
    await render();
    await expect.element(page.getByText("Deleted elsewhere")).toBeInTheDocument();
    // Another admin deleted it, and a visitor sent a new one, after this page loaded.
    fakeDb.feedback.items = [feedbackFaketory.build({ message: "Sent since" })];

    await userEvent.click(page.getByRole("button", { name: /More actions for the feedback/ }));
    await userEvent.click(page.getByRole("menuitem", { name: "Delete" }));
    await userEvent.click(page.getByRole("button", { name: "Delete", exact: true }));

    await expect.element(page.getByText("Sent since")).toBeInTheDocument();
    await expect.element(page.getByText("Deleted elsewhere")).not.toBeInTheDocument();
  });

  it("keeps receiving flight outcomes on the Feedback page", async () => {
    const { pinia } = await render();
    socket.handlers?.onMissionUpdated(missionFaketory.build({
      state: "COMPLETED", ended_at: "2026-01-01T00:01:00Z",
    }));

    expect(useFlightOutcomesStore(pinia).recent.map(({ kind }) => kind)).toEqual(["COMPLETED"]);
  });

  it("says so when there is no feedback yet", async () => {
    await render();

    await expect.element(page.getByText("No feedback yet.")).toBeInTheDocument();
  });

  it("shows why the list could not load", async () => {
    worker.use(feedbackEndpoints.listFailsWith(403));

    await render();

    await expect.element(page.getByRole("alert")).toHaveTextContent("Not allowed");
  });
});
