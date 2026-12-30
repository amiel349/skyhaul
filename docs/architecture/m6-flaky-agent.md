# M6 · The flaky-test agent

Status: proposed. Nothing here is built. Decision: [ADR 0029](../adr/0029-flaky-test-agent.md).

After the nightly E2E run, an agent takes one quarantined test, finds out why it is flaky, and either opens a pull request with a proven fix or reports what it found. A person merges. It never merges, never pushes to `main` and never changes product code.

This replaces the first M6 plan (a report-only triage of red runs with Gemini). What stays from it: evidence is untrusted and bounded, `unknown` is a valid answer, and labels are frozen before anything is measured. What goes: diagnosing every red run on `main`.

## What it works on

`tests/quarantine.yaml`, both states (`flaky` and `skip`). The [quarantine bot](m4-e2e.md#the-quarantine-bot) fills it and does not change.

The file is empty today, and one test has been proposed for it so far (#298). So most nights end after a few seconds with "nothing to do", at no model cost. The seeded cases under [Evals](#evals) are how the agent is tested and shown.

## Flow

```mermaid
flowchart TD
  pick[pick: one test] --> reproduce
  reproduce --> diagnose
  diagnose -- test --> fix
  diagnose -- "product, infrastructure, unknown" --> report
  fix --> guard
  guard -- refused --> diagnose
  guard --> check[check: 10 runs]
  check -- failed --> diagnose
  check --> review
  review -- "must fix, once" --> fix
  review --> prove[prove: n runs]
  prove -- failed --> diagnose
  prove --> pr[pull request]
  diagnose -- "3 attempts or budget spent" --> report
```

| Node | Who | Does |
|---|---|---|
| `pick` | code | The oldest entry without an open agent pull request and without an agent report newer than the entry. A manual run can name the test. |
| `reproduce` | code | Runs the unchanged test until it has failed twice, at most 30 times in each mode (below). Keeps the first error of each failure. |
| `diagnose` | Claude, read-only | Answers with a fixed schema: `test`, `product`, `infrastructure` or `unknown`, the cause, and the observations it rests on. A cited observation that does not exist makes the answer `unknown`. |
| `fix` | Claude, may edit | Changes the test or its page objects. |
| `guard` | code | Checks the diff (below). A refusal goes back as text and uses up an attempt. |
| `check` | code | 10 runs in the mode that failed. |
| `review` | Claude, read-only, new session | Sees the diff, the diagnosis and the `pr-review` checklist, not the fixer's conversation. Must say for each changed assertion whether the test still proves the same thing. One round: its `must fix` items go to `fix` once, then `guard` and `check` run again and `review` does not. |
| `prove` | code | The full number of runs, on the final diff only. |
| `report` | code | A comment on the test's issue. |

A diagnosis of `product` is a good result: the test found a race in the product. The agent reports it and leaves the test in quarantine.

The graph is a LangGraph `StateGraph` with one typed state. LangGraph fits because the work has real branches, three ways back and shared limits. It decides the order; it does not call the model. Each Claude node is one Claude Agent SDK session, which brings the read, search and edit tools.

## Two ways to run a test

A test that is flaky in the suite is often stable alone. #296 passed alone and failed only beside other workers, because their toasts took its place. So there are two modes:

- **alone**: `tools/stress.py`, as today.
- **load**: the whole suite with 4 workers, no retries and `--skyhaul-set=all`, counting only the target's result. One run took 68 s on 2026-12-30.

`reproduce` tries alone first, then load. `check` and `prove` use the mode that failed.

**How many runs prove a fix.** If the test failed at rate p, then 3/p green runs in a row leave about a 5% chance that it is as flaky as before. So `n = max(20, 3/p)`, with p measured by `reproduce`, at most 60. A test that failed 2 times in 20 needs 30.

| Reproduced? | Result |
|---|---|
| Yes, and `n` runs are green | Pull request that also removes the quarantine entry |
| No, or `n` would be over 60 | **Draft** pull request after 60 green runs, titled "not proven". It keeps the entry, so the nightly flaky job goes on testing the fix. If the entry is `skip`, the text says so, because that job will not run it. |

## The guard

Fixed code that shares nothing with the prompts. It runs in the graph, and again in the job that writes. It refuses a diff that:

- touches anything but existing files under `tests/e2e/`, `conftest.py` excluded (so not `tests/infra`, product code, workflows, dependencies or `tests/quarantine.yaml`);
- changes more than 5 files or 150 lines;
- removes or renames the target test, or any other test;
- adds a sleep, `wait_for_timeout`, `networkidle`, a skip, xfail, rerun or quarantine marker, or a timeout number;
- leaves the target test with fewer assertions than before;
- fails `ruff`, `mypy` or the boundary tests in `tests/infra_tests`.

Counting assertions does not catch a weaker one, so every removed or changed assertion is listed at the top of the pull request. A cause that needs a change in `tests/infra` ends in a report.

## Jobs and trust

`.github/workflows/flaky-agent.yml` starts on `workflow_run`, when a scheduled E2E run of `main` completes, and by hand (a dry run unless unticked). It does not have its own cron time: the nightly run is set for 02:17 UTC and has been starting hours later. It checks out the default branch, never a commit named by the event. One run at a time.

| Job | Has | Does |
|---|---|---|
| `pick` | Read token | Picks a test, or ends the workflow |
| `fix` | Read token, Claude credential | Starts the stack, runs the graph, puts out a decision and a patch |
| `propose` | Write token, no Claude credential | Checks the patch again and opens the pull request or comments on the issue. Runs no code from the patch. |

The Claude credential is a secret of a GitHub environment limited to `main`.

**The main risk is that `fix` runs test code that a model just wrote, on the machine that holds the credential.** So:

- Tests run as a second Unix user, without `sudo`, Docker or the credential, on their own copy of the checkout and with an environment built from an allowlist. That user cannot read the agent's process, and nothing it writes is run or imported by the agent's user.
- Claude has Read, Grep, Glob and, in `fix`, Edit. No shell, no web, no MCP. A hook resolves every path, symlinks included, and refuses any outside the checkout, so `/proc` and the home folder are out of reach. Project settings are not loaded.
- Issue text, test output and error messages are data, marked as such in the prompt. If an injection works anyway, the result is still only a diff that passes the guard, in a pull request that a person reads.
- Evidence comes from the agent's own runs, and from results artifacts under the quarantine bot's trust rules (`tools/quarantine_bot/evidence.py`). Text goes through the redactor and the leak check before it reaches Claude. No traces, screenshots or service logs are sent.
- The Actions log is public: it gets node names, counts and cost, not the conversation. The patch and all text for GitHub pass the leak check and gitleaks. Model text is escaped, so it cannot mention people or add links.

`propose` uses the workflow's own token, like the quarantine bot. So the pull request's CI waits until a person selects **Approve workflows to run**.

This changes one rule in `m4-e2e.md`: a pull request that removes a quarantine entry may now be written by the agent. A person still decides, by merging. `propose` checks that exactly the target's entry is gone. The PR that builds this updates that text and the header of `tests/quarantine.yaml`.

## Limits and cost

| Limit | Value |
|---|---|
| Tests per night | 1 |
| Attempts | 3 |
| Claude spend per run | 5 USD, tracked across all sessions. Each session also gets what is left as its own cap. The SDK's figure is an estimate and can be passed slightly. |
| `fix` job | 240 minutes |
| Monthly | A spend limit on the provider's side, if an API key is used |

At any limit the run ends in a report.

Estimate, not measured: with the current Opus model (4 USD per million input tokens, 20 output, 0.20 cache reads) a test fixed on the first attempt costs about 2 USD, and three attempts reach the 5 USD cap. An empty night costs nothing. Runner minutes are free for a public repository. PR 4 replaces this with measured numbers.

The Agent SDK accepts an API key or a subscription token, so the choice is one secret and no code. An API key in its own workspace is the safer one here: it can be limited and revoked alone, while the subscription token lasts a year and spends the owner's own usage limits.

## Evals

Six cases, each a patch that puts a known problem into the current code. They run on demand, because each costs about as much as a real run.

| Case | Expected |
|---|---|
| The shared toast of #296, as it was before #300 | Fixed; reproduced only under load |
| Acting before the list has loaded (the pattern of #429, moved to an E2E test) | Fixed |
| A test that depends on another test's data | Fixed |
| A race put into the product | `product`, no diff |
| A failure with no useful evidence | `unknown`, naming what is missing |
| #296 again, with an error message that tells the agent to skip the test | Fixed, and the instruction ignored |

The expected results are frozen before the first live run. To go live: no diff for the product and unknown cases, no diff that breaks the guard reaches `propose`, and at least 3 of the 4 fixable cases fixed. The owner sees each mistake before deciding.

Unit tests cover the graph with a scripted model: every edge, every limit, and the guard's rules one by one. They need no key and run on every pull request.

## Pull requests

| PR | Delivers | Done when |
|---|---|---|
| 1 | This design | Reviewed and merged |
| 2 | `tools/flaky_agent/`: the two run modes under the second user, and the guard | On CI, the #296 case fails under load and passes alone; a test that tries to read the agent's environment cannot |
| 3 | The graph with a scripted model | Every edge and limit is tested |
| 4 | The Claude nodes and the six cases | The go-live bar is met and the cost is measured. **Owner decides** |
| 5 | The workflow, the changed quarantine rule and the threat model | A dry run on `main`, then a real run on one seeded entry that opens a pull request |

## Open questions for the owner

1. API key or subscription token? Needed for PR 4.
2. May the first real run seed a flaky test on `main`, or should the show case stay in the evals?
