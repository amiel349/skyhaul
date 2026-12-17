import { page } from "vitest/browser";
import { afterEach, describe, expect, it } from "vitest";
import { humanToken, resetHumanCheck, type Turnstile, type TurnstileOptions } from "../auth/humanCheck";
import { renderComponent } from "../../tests/render";
import HumanCheck from "./HumanCheck.vue";

/**
 * Cloudflare's widget, faked: the one third-party part this component drives (the real script needs
 * Cloudflare). Each execute() answers as the test scripted it: a token, an error, or a click first.
 */
function fakeTurnstile(answer: (options: TurnstileOptions, run: number) => void) {
  const seen = { rendered: [] as TurnstileOptions[], resets: 0, runs: 0 };
  const turnstile: Turnstile = {
    render(_container, options) {
      seen.rendered.push(options);
      return "widget-1";
    },
    execute() {
      seen.runs += 1;
      answer(seen.rendered[0] as TurnstileOptions, seen.runs);
    },
    reset() {
      seen.resets += 1;
    },
    remove() {},
  };
  window.turnstile = turnstile;
  return seen;
}

afterEach(() => {
  delete window.turnstile;
  resetHumanCheck();
});

const card = () => page.getByRole("heading", { name: "One quick check" });

describe("HumanCheck", () => {
  it("hands over a fresh token for each start, unseen, from the site key in managed mode", async () => {
    const seen = fakeTurnstile((options, run) => options.callback?.(`token-${run}`));
    await renderComponent(HumanCheck, { props: { siteKey: "site-key" } });

    const tokens = [await humanToken(), await humanToken()];

    expect(tokens).toEqual(["token-1", "token-2"]);
    expect(seen.rendered).toHaveLength(1);
    expect(seen.rendered[0]).toMatchObject({ sitekey: "site-key", appearance: "interaction-only" });
    expect(seen.resets).toBe(2);
    await expect.element(card()).not.toBeInTheDocument();
  });

  it("shows the check while Cloudflare wants a click, and hides it once answered", async () => {
    let finish: () => void = () => {};
    fakeTurnstile((options) => {
      options["before-interactive-callback"]?.();
      finish = () => {
        options["after-interactive-callback"]?.();
        options.callback?.("token-after-click");
      };
    });
    await renderComponent(HumanCheck, { props: { siteKey: "site-key" } });

    const token = humanToken();
    await expect.element(card()).toBeInTheDocument();
    await expect.element(page.getByText("Confirm you're a person, and your simulation starts.")).toBeInTheDocument();
    finish();

    await expect(token).resolves.toBe("token-after-click");
    await expect.element(card()).not.toBeInTheDocument();
  });

  it("fails the start when Cloudflare reports an error", async () => {
    fakeTurnstile((options) => options["error-callback"]?.("300030"));
    await renderComponent(HumanCheck, { props: { siteKey: "site-key" } });

    await expect(humanToken()).rejects.toThrow("The human check did not pass");
  });
});
