import { page, userEvent } from "vitest/browser";
import { describe, expect, it } from "vitest";
import { renderComponent } from "../../tests/render";
import DemoLimitView from "./DemoLimitView.vue";

describe("DemoLimitView", () => {
  it("says the daily limit is reached and leads staff to the sign-in page", async () => {
    const { router } = await renderComponent(DemoLimitView, { route: "/demo-limit" });
    await expect.element(page.getByRole("heading", { name: "Daily demo limit reached" })).toBeInTheDocument();

    await userEvent.click(page.getByRole("link", { name: "Staff sign in" }));

    await expect.poll(() => router.currentRoute.value.name).toBe("login");
  });
});
