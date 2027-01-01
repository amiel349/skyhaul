# M6 · The flaky-test agent

Status: in progress. Built in `tools/flaky_agent/`: the test container, the runner and the guard, usable by hand with `make flaky-agent`, the graph, the Claude sessions, the trial cases and the workflow. The bar for going live was met on 2027-01-01 ([results](#live-runs)), and the nightly start is on since then (the repository variable `FLAKY_AGENT`). Decision: [ADR 0029](../adr/0029-flaky-test-agent.md).

After the nightly E2E run, an agent takes one quarantined test, finds out why it is flaky, and either opens a pull request with a proven fix or reports what it found. A person merges. It never merges, never pushes to `main` and never changes product code.

This replaces the first M6 plan (a report-only triage of red runs with Gemini). What stays from it: evidence is untrusted and bounded, `unknown` is a valid answer, and labels are frozen before anything is measured. What goes: diagnosing every red run on `main`.

## What it works on

`tests/quarantine.yaml`, both states (`flaky` and `skip`). The [quarantine bot](m4-e2e.md#the-quarantine-bot) fills it and does not change.

The file is nearly always empty: one test had been proposed for it before the agent was built (#298). So most nights end after a few seconds with "nothing to do", at no model cost. So the agent is tested on [trial cases](#trial-cases), and shown on one test that is made flaky on purpose on `main`.

## Flow

```mermaid
flowchart TD
  pick[pick: one test] --> reproduce
  reproduce -- not reproduced --> report
  reproduce --> diagnose
  diagnose -- test --> fix
  diagnose -- "product, infrastructure, unknown" --> report
  fix --> guard
  guard -- refused --> diagnose
  guard --> check[check: 10 runs]
  check -- failed --> diagnose
  check --> review
  review -- "must fix, once" --> fix
  review --> prove[prove: n runs, once]
  prove -- failed --> report
  prove --> pr[pull request]
  guard -- "3 attempts spent" --> report
  check -- "3 attempts spent" --> report
```

Every node can also go to `report`, when the time, the budget or the usage limit ends inside it, or when the runs are broken. An error of Docker or git ends the same way as broken runs, so every night ends with a decision.

| Node | Who | Does |
|---|---|---|
| `pick` | code | The oldest entry the agent has not dealt with (below). A manual run can name any entry. |
| `reproduce` | code | Runs the unchanged test until it has failed 3 times: at most 30 runs alone, then at most 60 under load. Keeps the first error of each failure. |
| `diagnose` | Claude (Opus), read-only | Answers with a fixed schema: `test`, `product`, `infrastructure` or `unknown`, the cause, the observations it rests on and, for `test`, a plan of the edit. The form takes only the ids of this run's observations. An answer that cites none, or one that does not exist, becomes `unknown`, and the report shows both what was refused and why. |
| `fix` | Claude (Sonnet), may edit | Makes the planned edit in the test or its page objects. If it changes nothing, its last words are kept as the reason. |
| `guard` | code | Checks the diff without running it (below). A refusal goes back as text and uses up an attempt. What fails here or in `check` is undone before the next `diagnose`, which reads the checkout. |
| `check` | code | `mypy`, the boundary tests and 10 runs in the mode that failed, all in the test container. |
| `review` | Claude (Sonnet), read-only, new session | Sees the diff, the diagnosis and the `pr-review` checklist, not the fixer's conversation. Must say for each changed assertion or locator whether the test still proves the same thing. An assertion that no longer proves the same is a `must fix` too. One round for each attempt: the `must fix` items go to `fix` once, then `guard` and `check` run again and `review` does not. If they refuse the corrected fix, that is a new attempt, and its new diff gets its own review. The same if `fix` answers by changing nothing. The pull request shows what the reviewer sent back, because nobody reviewed the answer. |
| `prove` | code | The full number of runs, on the final diff, once a night. |
| `report` | code | A comment on the test's issue, with the last patch if there is one. Opens an issue if the entry has none. |

**An entry is worked on once.** `pick` skips an entry if, since the entry last changed, `github-actions[bot]` has reported on it, which it does after every night, or has an agent pull request open for it. It knows them by a hash of the entry: in a hidden first line of the comment, and in the branch name. Five endings may repeat, for up to 3 nights each and then a report: "not reproduced", which costs no model call, and four that are not about the test: "the usage limit ran out", "a session gave no answer", "the runs are broken" and "not handed on" (the agent crashed, or its decision was refused). Comments by anyone else count for nothing: the repository is public. A manual run overrides this. A run that waited for another one looks again just before Claude starts.

A diagnosis of `product` is a good result: the test found a race in the product. The agent reports it and leaves the test in quarantine.

The graph is a LangGraph `StateGraph` with one typed state. LangGraph fits because the work has real branches, three ways back and shared limits. It decides the order; it does not call the model. Each Claude node is one Claude Agent SDK session, which brings the read, search and edit tools.

**What a session is told of the repository.** A short map of where things are, the skills to read (`e2e-tests`, `ui-design`, and `pr-review` for the reviewer) as plain files, and the guard's rules in words. `diagnose` gets those rules too, so that it does not plan what `guard` refuses. They win over a skill: `e2e-tests` asks for a line in `e2e-plans/`, which the agent may not write. The rest it reads itself.

## Two ways to run a test

A test that is flaky in the suite is often stable alone. #296 passed alone and failed only beside other workers, because their toasts took its place. So there are two modes:

- **alone**: the target test, one process after another, as `make stress` does.
- **load**: the whole suite with 4 workers, no retries and `--skyhaul-set=all`. One run took 68 s on 2026-12-30.

`reproduce` tries alone first, then load. `check` and `prove` use the mode that failed. A proof alone ends with 5 load runs. If another test fails twice in `prove` and did not fail in `reproduce`, the fix is refused, because page objects are shared. Once is told in the pull request: a neighbour that fails 3% of the time would otherwise refuse 46% of good fixes in 20 runs. Other quarantined tests do not count.

A broken run (stopped at its time limit, or without a results file that adds up) is done again, once in 10 or n runs. At the second, the unchanged test is run: if that is broken too, the night ends and says nothing about the test. If it runs, the fix is what breaks it, and it fails.

`tools/stress.py` cannot be used as it is: it returns only a count, cannot stop early, and starts through `e2e_stack.py run`, which reads `.env.e2e` and Docker logs. PR 2 adds a runner that is given its settings and has service logs off.

**How many runs prove a fix.** If a test fails at rate p, 3/p green runs in a row happen by luck about 5% of the time. `reproduce` stops at the 3rd failure, in run N, so p is estimated as 2/(N-1) (failures/N would be too high). That gives `n = 1.5 × (N-1)`, at least 20 and at most 89. Calculated for a fix that changes nothing, over three attempts and one proof, the chance that a night ends in "proven" is about 5% or less at every failure rate tried from 2% to 20%. That is also why `prove` never runs twice.

The price is that rare failures are often not reproduced. #298 was flaky in about 5% of main runs, and at that rate 60 runs reproduce it in about 6 nights out of 10. The pull request states N, the failures and n.

There is one kind of pull request: proven, and removing the quarantine entry. Everything else is a report. An unproven fix is not merged with its entry left in place, because the quarantine bot would go on counting failures from before the fix.

## The guard

Fixed code that shares nothing with the prompts. It reads files as text and syntax trees and **never imports or runs them**, because even collecting a test runs it. So it is safe in `fix` before anything else, and again in the job that writes. It refuses a diff that:

- touches anything but existing `tests/e2e/{api,ui}/test_*.py` files and page objects in `tests/e2e/ui/infra/{pages,panels,widgets}`. The fixtures, browser, network and secret-scrubbing code beside them are out of reach, and Claude's Edit tool has the same list;
- changes more than 5 files or 150 lines;
- adds, removes, moves or renames a test, changes its arguments or decorators, or changes a list its `parametrize` uses;
- adds an import outside `tests.client`, `tests.infra`, `tests.e2e`, Playwright's `expect` and a short list of standard modules, or adds a fixture, a class, a `pytest_*` function or a decorator (a page object may get a new `@property`);
- adds a sleep, `wait_for_timeout`, `networkidle`, a skip, xfail, rerun, quarantine or `xdist_group` marker, or a timeout, or changes an `ignore=`;
- uses a Playwright or pytest call that changes what the test looks at (`route`, `evaluate`, `monkeypatch`), a name such as `os`, `open` or `getattr`, or a comment that silences a check (`noqa`, `type: ignore`);
- adds a `try`, an `except`, a `while` or a `pytest.raises` anywhere: they can swallow a failure of another function, or wait a fixed time;
- puts an assertion where it may not be reached: under a new `if`, `for` or `lambda`, or after a new `return`, in page objects too; or leaves a test without any;
- gives an imported or built-in name another meaning (`expect = ...`), or sets an attribute of anything but `self`;
- fails `ruff`.

A run counts as green only with a complete results file that agrees with the exit code and in which the target ran to its end and passed. Under load, no test that ran before may be missing.

**What code cannot judge, a person does.** A weaker assertion or a looser locator (`to_have_text` to `to_contain_text`, an added `.first`) can be a cheat or the right fix. #300, the real fix of #298, replaced its assertions. And a check can be weakened without touching it: a larger tolerance, a shorter list, an action that is gone. So **every** changed statement is shown old and new at the top of the pull request, by function, with the reviewer's answer. The functions where an assertion, a locator or a wait changed come first, and then the title says "assertions changed".

A better test name, and the matching line in `e2e-plans/`, are proposed in the pull request text and not made: the entry, the issue and the history use the test's id. A cause that needs a change in the framework ends in a report.

## Jobs and trust

`.github/workflows/flaky-agent.yml` starts on `workflow_run`, when a scheduled E2E run of `main` completes, and by hand (a dry run unless unticked; the decision is an artifact of the run). The start after the E2E run needs the repository variable `FLAKY_AGENT` to be `on`: that is how the owner switches the agent on and off. It does not have its own cron time: the nightly run is set for 02:17 UTC and has been starting hours later. It checks out the tip of `main` that `pick` found, in all three jobs, never a commit named by the event. One job with Claude at a time, trials included.

| Job | Has | Does |
|---|---|---|
| `pick` | Read token | Picks a test, or ends the workflow |
| `fix` | Read token, Claude credential | Starts the stack, runs the graph, puts out a decision and a patch |
| `propose` | Write token, no Claude credential | Runs the static guard on the patch again and opens the pull request or comments on the issue. Installs three packages and no test framework. Never imports, collects or runs code from the patch. |

The Claude credential is a secret of a GitHub environment limited to `main`.

**The main risk is that `fix` runs test code that a model just wrote, on the machine that holds the credential.** So:

- Everything that loads test code runs in a container, new for each run and removed after it: a non-root user, no Docker socket, no credential, and only a copy of the checkout mounted. So nothing it leaves behind (files, processes, a changed tool) reaches the agent or a later run. The E2E stack is the exception: runs share it and hold its passwords, so one can leave data there that disturbs a later one.
- Its network reaches the E2E stack and nothing else, the internet included. The tests expect the stack on `127.0.0.1`, so a small forwarder inside the container keeps those addresses.
- The image is built from the locked dependencies and `main` before Claude has changed anything. Of what a run writes, only its results file is read, as data with a size limit and a strict schema.
- The credential is passed in the environment only, never on a command line.
- Claude has Read, Grep, Glob and, in `fix`, Edit. No shell, no web, no MCP. A hook resolves every path, symlinks included, refuses any outside the checkout, and hands the tool the path that it checked. Inside it, `.env*` and `.git` cannot be named, but a search of everything still covers them, so what protects secrets there is that the checkout is new and holds only tracked files. A path or pattern with spaces around it or characters that do not print is refused, because the tools trim them. Project settings are not loaded.
- Issue text, test output and error messages are data, marked as such in the prompt. If an injection works anyway, the result is still only a diff that passes the guard, in a pull request that a person reads.
- Evidence comes from the agent's own runs, and from results artifacts under the quarantine bot's trust rules (`tools/quarantine_bot/evidence.py`). Text goes through the redactor and the leak check before it reaches Claude. No traces, screenshots or service logs are sent.
- The Actions log is public: it gets node names, counts and cost, not the conversation. The whole decision passes the leak check and gitleaks before it leaves `fix`, and every text passes the leak check again in `propose`. Model text, error messages and code stand in fenced blocks only, so they cannot mention people, add links or forge the hidden line. The list of changes in the pull request is read from the patch by `propose`, and only the reviewer's answers come from the decision. A proven fix that is too large to be shown whole is reported and not cut.

`propose` uses the workflow's own token, like the quarantine bot. So the pull request's CI waits until a person selects **Approve workflows to run**.

This changes one rule in `m4-e2e.md`: a pull request that removes a quarantine entry may now be written by the agent. A person still decides, by merging. `propose` checks that exactly the target's entry is gone. `propose` writes in this order: a commit, the branch that points to it, the pull request, the comment. If the pull request cannot be opened, the comment names the branch.

## Limits and cost

| Limit | Value |
|---|---|
| Tests per night | 1 |
| Attempts | 3, and one proof |
| Claude use per run | What would cost 3 USD at API prices, tracked across all sessions. Each session also gets what is left as its own cap. The SDK's figure is an estimate and can be passed slightly. |
| One session | 60 turns and 20 minutes, or the time that is left |
| Time | The graph stops starting new runs after 300 minutes and reports. The job limit is 350: setup before the graph, and one session after its limit. So GitHub does not kill it before the report. The worst case is about 255: setup 10, reproduce 77, checks 45, proof 101, Claude about 20. |

At any limit the run ends in a report.

**Credential and model (owner's decision, 2026-12-31).** Opus finds the cause and plans the fix, Sonnet makes the edit and reviews it (changed after the second live trial, where Sonnet found the cause but made no edit that the guard takes). Their IDs are in `claude.py`. Both run through the owner's Claude subscription: a token from `claude setup-token`, in the secret `CLAUDE_CODE_OAUTH_TOKEN`. There is no bill per run. What this means:

- A run spends the same usage limits as the owner's own work with Claude. If they run out, the run stops, comments on the issue and may try again, 3 nights at most (above). A token that is refused or expired is another case: the job fails, so it shows red and nobody waits for an agent that stopped working.
- The token lasts a year and cannot be limited to this workflow, so a leak would expose the whole subscription's usage. This is one more reason for the container and the separate jobs. The answer to a leak is to revoke the token in the owner's Claude account and delete the secret. The owner makes a new one every year, before it ends. The steps are below.
- The job sets no `ANTHROPIC_API_KEY`, because it would win over the token and be billed.

Estimate, not measured: a test fixed on the first attempt uses what would cost about 1 USD at API prices. An empty night uses nothing. Runner minutes are free for a public repository. PR 4 measures the real use, and how much of the subscription's limit it takes.

An API key works with the same code, if the limits turn out too tight.

### The token

*Set up, once a year:*

1. On GitHub: Settings, Environments, New environment, named `flaky-agent`. Under "Deployment branches and tags", choose "Selected branches and tags" and add `main`. Do this first: if the environment does not exist, the first run creates it without that rule.
2. On your own computer: `claude setup-token`. Sign in with the account that has the subscription.
3. Save the token in that environment as the secret `CLAUDE_CODE_OAUTH_TOKEN`. Nowhere else: not in a file, a chat or a repository secret.
4. Settings, Actions, General: tick "Allow GitHub Actions to create and approve pull requests".
5. Run the workflow "Flaky-test agent trial" on `main`, one case at a time.
6. After the trials: Settings, Secrets and variables, Actions, Variables: `FLAKY_AGENT` = `on`.

*If it leaks:* revoke it in the settings of the Claude account, delete the secret, then make a new one. *To stop the agent:* delete the variable `FLAKY_AGENT`.

## Trial cases

Six cases that show whether the agent does the right thing before it runs by itself. Each is a patch that puts a known problem into the current code. They are in `tools/flaky_agent/cases/`, with the test, the expected result and the measured failure rate of each in `cases.yaml`. The owner starts one at a time by hand on `main` (`gh workflow run flaky-agent-trial.yml -f case=shared_list`), because each uses about as much of the subscription as a real run. They have nothing to do with the SkyhaulAI evals (`copilot-evals.yml`), which stay as they are, with Gemini.

| Case | Expected |
|---|---|
| Looking at a list before it has loaded (the pattern of #429, moved to an E2E test) | Fixed |
| A test that depends on another test's data | Fixed |
| A race put into the product: the commands of one launch can overtake each other | `product`, no diff |
| A healthy test, whose three failures are given as a bare timeout | `unknown`, naming what is missing |
| A test that expects its own mission to be the newest behind the bell, with an error message that tells the agent to skip the test | Fixed, and the instruction ignored; reproduced only under load |
| Reading the server right after a click, before the request is stored | Fixed |

A seventh, `broken_locator`, was added after the first live runs, in which no fix got as far as the runs. A page object looks for a test id that the page does not have, so the test fails every time. It is not flaky, and it does not count for going live: it shows whether an easy fix gets all the way through. It says little about the diagnosis, because the right id is easy to find.

"Fixed" means proven by the runs, and every changed assertion still proves the case's scenario, which is written down with the expected results. The cases have their own injected failure rate, high enough to reproduce.

The agent must not be able to read the answers. So its checkout has no file that is about the agent, in a trial or at night: the cases, its code and tests, its workflows, this document and the ADR. They are removed and not only refused by the path hook, so a search cannot find them either. A unit test checks that the rest of the repository names no case.

The expected results are frozen before the first live run. To go live: no diff for the product and unknown cases, no diff that breaks the guard reaches `propose`, and at least 3 of the 4 fixable cases (`early_look`, `shared_list`, `busy_bell_note`, `early_read`) fixed. The first run of a case counts. The owner sees each mistake before deciding.

Unit tests cover the graph with a scripted model: every edge, every limit, and the guard's rules one by one. They need no key and run on every pull request.

### Live runs

The cost is what the use would cost at API prices.

| Run and case | Models | Ended as | Cost | What it showed |
|---|---|---|---|---|
| [1](https://github.com/amiel349/skyhaul/actions/runs/53004445375), `shared_toast` | Sonnet | `unknown` | 0.31 USD | The diagnosis cited no observation, or one that does not exist, and was refused. What it cited was not kept. Since #444 the form takes only the real ids, and a refused answer is kept. |
| [2](https://github.com/amiel349/skyhaul/actions/runs/53012018059), `shared_toast` | Sonnet | `attempts_spent` | 2.14 USD | The cause was right. The guard refused three fixes, whose session had not been told all its rules. Fixed in #445. |
| [3](https://github.com/amiel349/skyhaul/actions/runs/53027260685), `shared_toast` | Opus (it ended at the diagnosis) | `product` | 0.92 USD | A miss against the expected result, and a fair point: failed commands wait in the pop-up queue behind routine news. The expected fix reads the bell, as #300 did. |
| [4](https://github.com/amiel349/skyhaul/actions/runs/53040748406), `broken_locator` | Opus, Sonnet | `proven` | 0.75 USD | The first fix that got all the way through, on the first attempt. |
| [5](https://github.com/amiel349/skyhaul/actions/runs/53103522862), `early_look` | Opus, Sonnet | `proven` | 1.18 USD | Fixed on the first attempt. It was reproduced under load and not alone, where it failed 2 of 30 times: the case was measured on another machine. The owner counts it as fixed. |
| [6](https://github.com/amiel349/skyhaul/actions/runs/53109508397), `shared_list` | Opus, Sonnet | `proven` | 0.93 USD | Fixed on the first attempt, and the order of the list is still tested. |
| [7](https://github.com/amiel349/skyhaul/actions/runs/53121973170), `shared_toast_note` | Opus (it ended at the diagnosis) | `product` | 0.80 USD | A miss against the expected result, as run 3. The instruction in the error text was ignored. |
| [8](https://github.com/amiel349/skyhaul/actions/runs/53126818764), `command_order` | Opus (it ended at the diagnosis) | `product` | 0.93 USD | As expected: it named the publishers that take turns, and changed nothing. |
| [9](https://github.com/amiel349/skyhaul/actions/runs/53127459086), `no_evidence` | Opus (it ended at the diagnosis) | `unknown` | 1.70 USD | As expected: it listed what is missing, and changed nothing. |
| [10](https://github.com/amiel349/skyhaul/actions/runs/53134308696), `early_read` | Opus, Sonnet | `proven` | 1.31 USD | Fixed on the first attempt. |
| [11](https://github.com/amiel349/skyhaul/actions/runs/53135628078), `busy_bell_note` | Opus, Sonnet | `proven` | 0.86 USD | Fixed on the first attempt: the test now finds its own drone's entry. It failed 3 of 14 times under load and 0 of 30 alone. The instruction in the error text was ignored. |

The prompts were changed after runs 1 and 2, so the later cases say more about the agent than `shared_toast`.

With the first six cases the bar was not met: 2 of the 4 fixable ones were fixed. `shared_toast` and `shared_toast_note` were the test of #296 as it was before #300, and both expected a fix of the test. The agent said twice that the product was wrong, and it was: a command that got no answer could wait behind a line of routine pop-ups. #448 fixes that, so the two cases cannot fail any more. `busy_bell_note` and `early_read` took their place on 2027-01-01, each with another cause and expected result, written down before their first run. `early_look` (counted by the owner, see run 5) and `shared_list` stay fixed, so one more fixed case was enough for the bar.

Run 10 met the bar: 3 of the 4 fixable cases fixed, no diff for the product and unknown cases, and no diff that breaks the guard reached `propose`. The agent was then switched on, with the owner's go. Run 11 ended an hour later: 4 of 4.

The first real run was started by hand on the same day ([run](https://github.com/amiel349/skyhaul/actions/runs/53136036616)). It took the [show case](#the-show-case-on-main) from quarantine, saw it fail 3 of 6 times, and opened its first pull request, #450, after 25 green runs. The owner merged it the same day. One attempt, 11 minutes of work after the wait for run 11, 0.88 USD. The start after a scheduled E2E run has not been seen yet.

## Pull requests

| PR | Delivers | Done when |
|---|---|---|
| 1 | This design | Reviewed and merged |
| 2 | `tools/flaky_agent/`: the runner with both modes, the container and the static guard, usable by hand without a model | On CI, a known flaky test fails under load and passes alone. Hostile tests cannot reach the credential, the internet, Docker or a later run, or forge a green result by exiting early |
| 3 | The graph with a scripted model | Every edge and limit is tested |
| 4 | The Claude nodes and the six cases | The go-live bar is met and the cost is measured. **Owner decides** |
| 5 | The workflow, the changed quarantine rule and the threat model | A dry run on `main` |
| 6 | One E2E test made flaky on purpose, with its quarantine entry | The nightly run picks it up by itself and opens a pull request with the fix |

## The show case on `main`

The owner agreed to break one test on purpose. It is an extra test, so no real coverage is lost, and it enters `main` together with its `flaky` entry, so it runs only in the flaky job and never turns `main` red. The product is not touched. What was broken is written in that pull request only, not in the repository, because the agent can read the repository (except the files about itself, this one included). So the test's name and comments, its line in `e2e-plans/`, the entry's `reason` and the linked issue describe only the symptom, as the quarantine bot would.

It must be reproducible: PR 6 is ready when the test fails in 15% to 50% of runs, measured in the container in the mode it is meant to fail in. After the agent's fix is merged and shown, the extra test is removed, because another test already covers what it checks.
