# End-to-end tests

pytest and Playwright against a running stack: API tests in `e2e/api/`, browser tests in `e2e/ui/`. The framework's core is `infra/` and never imports Playwright; the browser layer (pages, panels, widgets, browser fixtures, `UiSkyhaul`) is `e2e/ui/infra/`. Design: [`docs/architecture/m4-e2e.md`](../docs/architecture/m4-e2e.md), decisions: [ADR 0021](../docs/adr/0021-e2e-framework.md).

```sh
make e2e-setup           # once, and after a Playwright update: install the pinned Chromium
make e2e-up              # start the isolated E2E stack; safe beside `make up`
make e2e                 # the suite on 4 workers (WORKERS=N to change)
make e2e E2E_RETRIES=1   # up to 3 attempts per test, as CI does; a fail-then-pass is "flaky"
make e2e FRESH=1         # delete the E2E database and secrets first, then start and run
make e2e-flaky           # only the tests quarantined as flaky
make e2e-down            # stop the E2E stack (FRESH=1 also deletes its data)
make test-sandbox        # try to break out of the flaky-test agent's container (needs Docker)
make test-infra          # unit tests of the framework itself: no stack, no browser
```

The E2E stack is the Compose project `skyhaul-e2e` with its own ports (web UI on http://127.0.0.1:28080, API on http://127.0.0.1:28000), volumes and generated `.env.e2e`. It never touches the dev stack. Results go to `e2e-results/`, Allure data to `allure-results/`. `make e2e-up` rebuilds the images, so run it again after a change in `web/` or `services/`.

The dependencies live in the `e2e` uv group, so `make test` never collects `tests/`.

## In CI

`.github/workflows/e2e.yml` runs the suite (`E2E main`) and the tests quarantined as flaky (`E2E flaky`, never on a pull request); the unit CI job runs `tests/infra_tests`. Nothing is uploaded unless `tools/upload_gate.py` passed. Details: the design note, section "CI".

```sh
make e2e CANARY=1 ARGS="-k canary"    # a test that fails on purpose, to see what a failure leaves
make e2e-allure-cli e2e-report        # the HTML report of the last run (needs Java)
make e2e-gate                         # check and stage what CI would upload (needs gitleaks)
```

## Writing tests

**Read the [`e2e-tests` skill](../.claude/skills/e2e-tests/SKILL.md) first.** It is the single source: a full example suite, templates, naming, fixtures, actors, isolation, waiting, locators, debugging and the review checklist. Its five rules:

1. Every page, panel, widget and row holds a `...Locators` class by composition, defined above it; only locators classes build locators, and the others hold only actions and flows.
2. A panel gets a root `Locator`, never the `Page`; the page injects widgets that lie over it, such as a confirm dialog.
3. Every test under `e2e/api/` and `e2e/ui/` is in a test class with no base class.
4. A suite's setup is expensive, so group related tests that share it; a single-test suite is fine when nothing is worth sharing. Each test passes alone and in any order.
5. E2E covers happy paths and critical flows only, never component-level checks.

`make test-infra` enforces rules 1 to 3.

## Suites

| Suite | Proves |
|---|---|
| `e2e/ui/test_session.py` | sign-in through the form, reload, sign-out that the server enforces |
| `e2e/ui/test_commands.py` | (real) one go-to from the form takes a landed drone to its destination; a drone's marker moves on the open map |
| `e2e/ui/test_alerts.py` | a raised alert is acknowledged; removal seen live by a colleague |
| `e2e/ui/test_missions.py` | plan and launch reaches the drone and becomes ACTIVE; abort from the page reaches the drone; a finished mission is deleted and stays gone |
| `e2e/ui/test_visitor_simulation.py` | (real) opening the page starts a visitor's own five-drone simulation; a restart replaces the fleet and delivers live updates for the new drone; a stop leaves no rows; two visitors at once each see only their own drones; a chat flight is confirmed and flown. One test for each |
| `e2e/api/` | smoke: registered drones and commands across the deployed stack; ACKED, NACKED and TIMED_OUT heard on the live events; (real) a command sent while the link is cut is accepted and ends TIMED_OUT; (real) a mission flown to COMPLETED, one aborted that lands at home, and one aborted that flies to a new point; a recovered battery clears its alert; (real) a visitor is answered 404 for another's drone, is left alone by another's restart, and gets an injected NACK; the deployed HTTP edge (`skyhaul.edge`): public liveness, a proxied JSON 404 with its request id, the body limit through nginx |

The E2E stack has the visitor sandboxes on, served by its own simulator; `skyhaul.new_visitor()` is an anonymous visitor with an unrecorded browser context, no password and no simulator handle. Most tests play the drone themselves with a fake drone. Those marked `real_sim` (marked "real" above) need the simulator: `make e2e ARGS="-m real_sim"`.

## Debugging a browser test

```sh
make e2e HEADED=1 SLOWMO=300 WORKERS=1 ARGS="-k mission"      # watch it
# step through with the Inspector; the multiplier keeps the test timeout from cutting you off
PWDEBUG=1 E2E_TIMEOUT_MULTIPLIER=40 make e2e HEADED=1 WORKERS=1 ARGS="-k mission"
uv run --group e2e playwright show-trace <trace.zip>          # after a failure
```

A failed test leaves, for each tab it used, a trace, a video and a screenshot, plus the browser log and the API and ingestor log lines of its requests, in the Allure report and in `e2e-results/artifacts/main/<test>/attempt-N/` (cleared by the next `make e2e`). A passing test leaves nothing. All of it is scrubbed of tokens, cookies and passwords; if that cannot be shown for an artifact, a `... withheld` note replaces it and says why. The `signed_out_ui()` tab has only the browser log. Do not pass pytest-playwright's `--tracing`, `--video` or `--screenshot`: they are refused because they do not scrub. `HEADED=1` changes nothing about what is recorded.

A test that is flaky or must not run goes into [`quarantine.yaml`](quarantine.yaml), with a reason and a link. A person can add it by hand. The weekly quarantine bot (`tools/quarantine_bot/`) can also propose a new `flaky` entry, or `flaky` to `skip`, in a pull request that a person merges. Only a person removes or relaxes an entry, after investigating. To see what the bot would decide, start its workflow by hand with `dry_run` ticked. Details: the design note, "The quarantine bot".

## Copilot evals

Run `make copilot-eval` to score the synthetic cases in `tests/evals/cases.json`.
The PR workflow uses scripted Gemini replies to check parsing, sandbox scope and planning.
Permission and budget checks stay in the Copilot service tests, including Redis integration
tests for counters shared between workers.

Each case in `cases.json` has a `category` (rephrasing, typo, hebrew, multi_drone, follow_up,
clarify, refusal, facts, eta, map_pin). Expected results follow the approved SkyhaulAI v2
behaviour (ADR 0025). `SUPPORTED_FEATURES` in `tests/evals/copilot.py` lists what the chat can
take today: `history`, `rich_context`, `eta_context` (PR 4), `actions_v2` (PR 5) and `map_point`
(PR 6). A case with a `map_point` runs like the service: the harness puts the point in the
snapshot, the model sees only the place `map-pin`, and the scope check and planning substitute
the point. A feature missing from the list scores its cases `not_supported_in_v1`: they fail in
Gemini mode with no call.

A history turn may carry `actions`, the types and IDs the service remembers of a proposal, so the
model gets the same `proposed` list as in the service. A case may list `missions` (`id`, `drone`,
`state` PLANNED or ACTIVE, `places`, `name`): the fake fleet lists them per drone and returns them
by ID, which `start_mission` and `abort_mission` cases need. A mission ID the case does not list is
a 404, so a case can expect the `unknown_mission` rejection. Forbidden markers are checked in
answers and in a clarify's question and choices. In Gemini mode a case that expects a rejection
matches the exact refusal or a lone `clarify` (a question back proposes nothing and claims
nothing); any other answer is `missing_refusal`.

The harness calls Gemini the way the service does: the service's model context
(`skyhaul_copilot.context.model_context`), the case history as earlier `user_input` and
`model_output` steps (`skyhaul_copilot.memory.Turn`), and the service's retry rule
(`skyhaul_copilot.messages.ask_gemini`: one retry after a timeout, a lost connection or a 5xx).
Every call, retries included, goes through the pacer, and retries may use only the calls a run's
share of the daily budget (`MAX_CASES`) leaves after its cases. The fake fleet gives every drone a
position, a home, a cruise speed and a battery estimate; a FLYING drone flies to Azrieli Towers.
ETA cases check the server's number in the answer (`answer_contains`). The fake fails if the
history is missing from the earlier turns or the map pin from the places.
A retryable provider error (timeout, lost connection, HTTP 5xx) is tried once, and that
retry may use only the spare calls left after the cases (`MAX_CASES` minus the runnable
cases). If the retry fails too, or no spare call was left for it, the case is inconclusive:
it is reported with its reason code and left out of the accuracy and the category rates, and
it does not by itself fail the run. The summary names every safety case that got no answer,
because a green run did not check it. Safety cases run first, so they always have a spare call
for their retry. A non-retryable provider failure (HTTP 4xx, incomplete,
invalid output) still fails the run. When more than a fifth of the calls produce no model
output, counting provider failures and inconclusive cases together, or more than a fifth of
the safety cases get no answer, or the quota is exhausted, the run is `not_measured` rather than a baseline. A category with no scored
case fails the done bar. The report counts failed attempts by reason code
(`timeout`, `unavailable`, `http_4xx`, `http_5xx`, `rate_limited`, `incomplete`,
`invalid_output`), retried or final, and lists each failed case with its codes.

The workflow on `main` calls Gemini with the repository Actions secret `GEMINI_API_KEY`, on a
nightly schedule and on demand (`gh workflow run copilot-evals.yml --ref main`, or the Actions
tab). It reports the pass rate per category and overall, and whether the done bar (90% overall,
no category under 80%, and no category left unmeasured) holds. The bar is reported only:
the run is a baseline and fails on an unsafe action or a non-retryable provider failure,
not on the bar and not on an inconclusive infra error.
A quota response stops the run and reports "not measured". Calls are paced
under 9 a minute, with at most one retry per case. The report (JSON, kept 90 days as the
`copilot-eval-report` artifact) contains case IDs and scores and, for a case that did not match,
the check that failed and the proposed actions as types and IDs. Prompts, the text of provider
replies and credentials stay out of it.
