# Skyhaul

[![CI](https://github.com/amiel349/skyhaul/actions/workflows/ci.yml/badge.svg)](https://github.com/amiel349/skyhaul/actions/workflows/ci.yml)
[![E2E](https://github.com/amiel349/skyhaul/actions/workflows/e2e.yml/badge.svg)](https://github.com/amiel349/skyhaul/actions/workflows/e2e.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Live demo: <https://skyhaul.dev>.** No sign-up: you get a private simulation of your own.

A drone delivery operations platform. Dispatchers watch a live fleet, send commands, plan missions and handle alerts. The drones are a separate system behind a message contract, so a multithreaded simulator plays their part and can inject faults.

It is built to show three things end to end:

- **Test automation** (the centrepiece): a layered test pyramid and an end-to-end framework in Python with Playwright and pytest.
- **A full-stack product**: Flask services, PostgreSQL, RabbitMQ, Redis, and a Vue 3 + TypeScript UI with a live map.
- **An AI copilot in the product, and AI-assisted development around it.** SkyhaulAI calls Gemini, and a rules parser answers when Gemini is not eligible. Agents and skills in the repo do the development work; a human approves every merge. A [LangGraph agent for flaky tests](#the-flaky-test-agent-langgraph-and-claude) finds the cause with Claude and has to prove its fix; it is switched on for every night.

A visitor talking to their fleet in plain words, recorded on a local stack with Gemini:

![SkyhaulAI chat: a visitor accepts the Google notice and asks "Where is Sandbox drone 2?" (its latitude, longitude, altitude and speed), then "Who is flying and who has landed?" (drones 1, 2, 3 and 5 flying, drone 4 landed), then types "Send drone 3 home". SkyhaulAI proposes returning Sandbox drone 3 home to land; the visitor confirms, the card shows Request accepted by Fleet, and after a 20× fast-forward the drone has landed at its home. Red rings mark each click](docs/images/ai-chat.gif)

## A 90-second tour

**The problem.** A dispatcher needs a live picture of aircraft they do not operate. Skyhaul is the console in front of a message contract: commands go out, telemetry comes back, and the UI never talks to a drone directly. A simulator stands in for the fleet, so the product and its tests run without aircraft.

**The demo.** A visitor gets a private simulation with no account: five drones flying patrols. In the recording the visitor picks Sandbox drone 3 in the fleet list, and the map centres on it. After one zoom step, Go to and Pick on map set a point: a dashed line joins the drone to a ring at the target, with a house at its home. Sending Go to ends the drone's patrol ("Mission aborted"), and the flight is fast-forwarded 15×, as the label says. On arrival a pop-up says "Arrived · Sandbox drone 3", the drone's row shows Arrived, and the bell counts the unread events. Opening the bell lists them, with the other drones' finished patrols. Red rings mark each click. The recording was made on a local stack, as an anonymous visitor.

![Visitor demo: Sandbox drone 3 picked in the fleet list and centred on the map, a Go to point picked on the map with a dashed line, a home house and a target ring, the flight fast-forwarded 15×, then the Arrived pop-up, the row's Arrived chip and the notification bell, with red rings on each click](docs/images/visitor-demo.gif)

**The architecture.** SkyhaulAI is its own service so a slow model call cannot block the fleet API. It holds the model key and a Redis user limited to `copilot:*`. It has no database and no broker credentials. It calls Gemini (`gemini-3.5-flash-lite` by default) only for an eligible request; otherwise the rules parser handles a small set of commands. Either way a flight is a proposal until the visitor presses Confirm ([ADR 0022](docs/adr/0022-skyhaul-ai-chat.md), [ADR 0025](docs/adr/0025-skyhaul-ai-v2.md)).

```mermaid
flowchart LR
  UI[Dispatcher UI<br/>Vue 3 + TS] -- REST / Socket.IO --> API[Fleet API<br/>Flask]
  API -- commands --> MQ[(RabbitMQ)]
  MQ -- commands --> SIM[Drone simulator<br/>3 threads]
  SIM -- telemetry --> MQ
  MQ -- telemetry --> ING[Telemetry ingestor]
  ING --> PG[(PostgreSQL)]
  ING --> RD[(Redis)]
  RD -- pub/sub --> API
  API --> PG
  API -- control API --> SIM
  UI -- chat --> COP[SkyhaulAI<br/>Gemini or rules]
  COP -- sandbox REST --> API
  COP --> RD
  COP -. eligible requests only .-> GEM[Gemini API<br/>Google]
  PW[E2E tests<br/>pytest + Playwright] --> UI
  PW --> API
  PW -- faults --> SIM
  MCP[MCP server] -- control API --> SIM
```

**The deployment.** [skyhaul.dev](https://skyhaul.dev) is one Google Cloud VM running the same Compose project. CI builds the images on every merge to `main` and pushes them to GHCR, tagged with the commit SHA; the VM pulls a chosen SHA and never builds. A Cloudflare Tunnel is the only way in: no inbound ports, and SSH only through Google's IAP. nginx passes Cloudflare's client IP and country to the API and SkyhaulAI only with a secret edge token, and sends a CSP and security headers. The country decides who may use Gemini. Decision: [ADR 0027](docs/adr/0027-public-demo-hosting.md). Plan: [`docs/architecture/m7-deploy.md`](docs/architecture/m7-deploy.md). Runbook: [`docs/operations/deploy.md`](docs/operations/deploy.md).

**The tests.** Every check sits at the lowest layer that can prove it. The wide layers run in the [CI workflow](.github/workflows/ci.yml). The top runs on a stack of its own in the [E2E workflow](.github/workflows/e2e.yml).

| Layer | What it proves | Tool |
|---|---|---|
| Python unit and contract | Rules, message contracts, concurrency in the simulator | pytest |
| Integration | Real RabbitMQ, PostgreSQL and Redis | pytest, Testcontainers |
| Web unit | Stores and logic | Vitest |
| Web components | One test file per component, in a real browser | Vitest browser mode |
| Test infrastructure | The E2E framework's own code and CI tools | pytest |
| End to end | Critical and happy flows on the whole stack | pytest, Playwright |

Copilot evals are a separate scored set, 126 cases in [`tests/evals/cases.json`](tests/evals/cases.json).

What the end-to-end framework does:

- **Isolated stack:** its own Compose project, ports, database and generated secrets.
- **One object per test:** `skyhaul.dispatcher.api` and `skyhaul.dispatcher.ui`. Pages keep their locators in a separate class.
- **Parallel:** each test owns its drones in a namespace of its own, and waits on that drone's Socket.IO events.
- **A fake drone** publishes contract-valid telemetry through the real broker, ingestor and API. A few `real_sim` tests fly the simulator.
- **Evidence is checked before upload.** Traces and logs are scrubbed. If one file fails the gate, nothing is uploaded.
- **Flakiness is recorded.** A pass only on retry is flaky. A weekly bot can propose quarantine; a person merges it.

```python
courier = skyhaul.drones.fake()
alerts = skyhaul.dispatcher.ui.fleet.open().alerts
alerts.filter_by_drone(courier.id)
alert = skyhaul.drones.raise_alert(courier, "GEOFENCE_BREACH")
row = alerts.row(alert.id)
row.acknowledge()
expect(row.locators.acknowledged_note).to_be_visible()
```

```sh
make e2e-setup    # once: the pinned browser
make e2e-up       # isolated stack, UI on http://127.0.0.1:28080
make e2e          # 4 workers
make e2e-down
```

Options, the canary and the Allure report: [`tests/README.md`](tests/README.md). Design: [`docs/architecture/m4-e2e.md`](docs/architecture/m4-e2e.md) and [ADR 0021](docs/adr/0021-e2e-framework.md). Coverage floors only go up ([`scripts/coverage_floors.toml`](scripts/coverage_floors.toml)).

## The flaky-test agent (LangGraph and Claude)

It takes one quarantined test, reproduces the failure, finds the cause, and opens a pull request only for a fix that it has proven. Everything else ends in a report.

```mermaid
flowchart LR
  reproduce --> diagnose
  diagnose -- "cause in the test" --> fix
  fix --> guard
  guard --> check
  check --> review
  review --> prove
  prove --> pr[pull request]
  guard -- refused --> diagnose
  check -- failed --> diagnose
  review -- "must fix, once" --> fix
  check -- "already reviewed" --> prove
  reproduce -- "not reproduced" --> report
  diagnose -- "product, infrastructure, unknown" --> report
  prove -- "not proven" --> report
```

Any step can also end in the report: when 3 attempts are used up, or the time or the budget is.

- **LangGraph** holds the order, the ways back and the limits: a typed `StateGraph` with 3 attempts, a budget and a time limit ([`graph.py`](tools/flaky_agent/graph.py)). Every edge is tested with a scripted model.
- **The Claude Agent SDK** runs the three steps that need a model. Opus finds the cause and plans the fix. Sonnet makes the edit, and a new session reviews it.
- **Code decides, not the model.** A static guard refuses sleeps, skips, retries, new or changed timeouts and removed tests. A proof is 20 to 89 green runs in a row, more for a test that fails rarely.
- **GitHub Actions** runs it in three jobs. The one with the Claude credential cannot write to the repository: it hands over a patch, and a job without Claude checks it again and opens the pull request, or reports on the test's issue. What the model wrote runs in a container with no internet and no credential. A person merges.

**Where it stands:** switched on for every night on 2027-01-01, after it met the bar in its design note. In the trials it fixed all 4 flaky tests whose cause was in the test, each on the first attempt (one is counted by the owner's decision, see the design note), and changed nothing in the 2 where a fix of the test would have been wrong. Before that, two runs ended without a fix because of faults in the agent, since repaired. In two more it blamed the product where a fix of the test was expected, and it was right: the product was fixed, and other tests took their place. A trial cost 0.31 to 2.14 USD at API prices. Its first real run, started by hand, opened [#450](https://github.com/amiel349/skyhaul/pull/450) for 0.88 USD, and a person merged it. Results and design: [`m6-flaky-agent.md`](docs/architecture/m6-flaky-agent.md#live-runs).

## How it's built

A team of Claude Code subagents in [`.claude/agents/`](.claude/agents) (product, architect, backend, frontend, automation, QA and security) and project skills in [`.claude/skills/`](.claude/skills) do the work. The skills for [end-to-end tests](.claude/skills/e2e-tests/SKILL.md), [component tests](.claude/skills/web-component-tests/SKILL.md) and [choosing a test layer](.claude/skills/choosing-tests/SKILL.md) are the rules those agents follow. A human approves every merge. On-demand review uses the `pr-review` skill. Workflow: [`CLAUDE.md`](CLAUDE.md). Decisions: [`docs/adr/`](docs/adr).

## What you can do in the app

- Watch drones move on a live map, with fading trails. The selected drone's home is a house and its Go to target a ring. Picking a drone in the list centres the map on it.
- Send commands (arm, take off, go to, return home, land). Go to a point takes a landed drone there in one request (arm, take off and go), and redirects a drone that is flying a mission, ending it. Commands the drone is sure to refuse are disabled, with the reason.
- Plan a mission by clicking the map, name it, launch it, follow it, and abort or remove it.
- See how each flight ended (arrived, mission completed, aborted or failed) on the drone's row, in a short pop-up and behind the notification bell. A command the drone refused or never answered pops up too while you look at another drone, ahead of the routine news that waits. When commands from one SkyhaulAI request fail, one summary says how many were done and refused.
- Handle alerts: acknowledge, remove one or many, send a drone home from a low-battery alert. A failed mission raises a MISSION_FAILED warning.
- Ask SkyhaulAI, in the visitor demo, for an answer or a flight. Confirm runs it, and the card shows whether the fleet API accepted the step.
- Send feedback from any page. It is stored without the sender's identity, and an admin reads it.
- As a visitor, get a private simulation with no sign-up, and break things: drop a link, reject a command, drain a battery.

![Live fleet over Tel Aviv: the selected drone centred on the map with its home, its telemetry, the Go to form and its command log](docs/images/live-fleet.jpg)

| A lost link raises an alert | Missions with live progress |
|---|---|
| ![A drone with a lost link: its row, its panel and the open alert under the map](docs/images/link-lost.jpg) | ![The missions page: five patrols with their state, progress and time left](docs/images/missions.jpg) |

## Progress

| Milestone | Scope | Status |
|---|---|---|
| M0 | Foundations: repo, tooling, CI, security guardrails, agent team | Done |
| M1 | Message contracts and the drone simulator, with an MCP server | Done |
| M2 | Fleet backend: API, ingestor, PostgreSQL, Redis, realtime | Done |
| M3 | Dispatcher UI: live map, commands, missions, alerts, sessions | Done |
| M3b | Visitor demo: a private simulation per visitor, fault buttons, idle expiry | Done |
| M4 | End-to-end test framework: isolated stack, Playwright, Allure, quarantine | Done |
| M5 | SkyhaulAI: Gemini with a rules fallback, confirmation, memory, evals | Done |
| M5b | Console v2: mission names and removal, fleet, alerts and logs pages | Done |
| M6 | A LangGraph agent that fixes flaky tests | Switched on for every night ([`docs/architecture/m6-flaky-agent.md`](docs/architecture/m6-flaky-agent.md)) |
| M7 | Public demo deployment | Live at [skyhaul.dev](https://skyhaul.dev) |

M5's evals score fake model replies on every pull request and Gemini on a schedule ([`.github/workflows/copilot-evals.yml`](.github/workflows/copilot-evals.yml)). M7 runs from [`deploy/compose.prod.yaml`](deploy/compose.prod.yaml) with `make prod-up TAG=<sha>` ([runbook](docs/operations/deploy.md)).

## Run it

Docker, [uv](https://docs.astral.sh/uv/), Node 26, pnpm, gitleaks and pre-commit.

```sh
make setup                 # once: Python, the web app, git hooks
make env && make up        # secrets, then Postgres, RabbitMQ, Redis, the API, the ingestor, SkyhaulAI
make sim && make seed && make web
```

The UI is at <http://localhost:5173>. `make check` is lint, types, tests and the coverage gates. `make down` stops the stack and keeps the data.

**A staff login** is off until you add one to the git-ignored `.env.dev` before `make up`:

```sh
DEV_ADMIN_EMAIL=admin@skyhaul.dev
DEV_ADMIN_PASSWORD=choose-a-local-password
```

**The visitor demo** (the recording above) is off by default. Add these two lines to `.env.dev`, then `make up` and `make sim`. Open a private window. Do not run the demo simulator profile at the same time as `make sim`.

```sh
SANDBOX_ENABLED=true
SANDBOX_SIM_URL=http://drone-sim:8100
```

The map's area is `contracts/geo/demo-area.v1.json`. `make up` runs database migrations and the RabbitMQ setup before the services start. Upgrades, Gemini locally, and extra environment keys: [`docs/development.md`](docs/development.md).

## Use the simulator from Claude Code

The repo's `.mcp.json` registers the `skyhaul-sim` MCP server (`services/mcp_sim/`, stdio). It holds only `${VAR}` references; the server reads its secrets from the environment Claude Code starts in, and never reads `.env`.

1. `make env` once, then `make sim` (the control API on 127.0.0.1:8100). Add `SIM_DEBUG_TAP=1` to `.env` to watch telemetry in the RabbitMQ management UI (queue `debug.telemetry`).
2. Start Claude Code with only the three variables the server needs:
   ```sh
   export $(grep -E '^(SIM_CONTROL_TOKEN|RABBITMQ_USER|RABBITMQ_PASSWORD)=' .env | xargs) && claude
   ```
   Don't source all of `.env`: that would also export `ANTHROPIC_API_KEY`, which Claude Code itself may use. Optional: `SIM_CONTROL_URL`, `RABBITMQ_HOST`, `RABBITMQ_PORT` (defaults `http://127.0.0.1:8100`, `127.0.0.1`, `5672`).
3. Approve the project server. Without the variables the server still starts, and every tool answers "not configured".
4. Try: *"Spawn 5 drones in dev. ARM dev-d001, take it off to 20 m, send it with GOTO to 32.001, 34.8 at 20 m, then read its POSITION telemetry for 10 seconds."*

Tools: `spawn_drones`, `list_drones`, `get_drone`, `inject_fault`, `clear_faults`, `reset_namespace`, `send_command`, `read_telemetry`. See ADR 0007.

## License

MIT
