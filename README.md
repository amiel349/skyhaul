# Skyhaul

[![CI](https://github.com/amiel349/skyhaul/actions/workflows/ci.yml/badge.svg)](https://github.com/amiel349/skyhaul/actions/workflows/ci.yml)
[![E2E](https://github.com/amiel349/skyhaul/actions/workflows/e2e.yml/badge.svg)](https://github.com/amiel349/skyhaul/actions/workflows/e2e.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A drone delivery operations platform. Dispatchers watch a live fleet, send commands, plan missions and handle alerts. The drones are a separate system behind a message contract, so a multithreaded simulator plays their part and can inject faults.

It is built to show three things end to end:

- **Test automation** (the centrepiece): a layered test pyramid and an end-to-end framework in Python with Playwright and pytest.
- **A full-stack product**: Flask services, PostgreSQL, RabbitMQ, Redis, and a Vue 3 + TypeScript UI with a live map.
- **An AI copilot in the product, and AI-assisted development around it.** SkyhaulAI calls Gemini, and a rules parser answers when Gemini is not eligible. Agents and skills in the repo do the development work; a human approves every merge. Failure triage is planned and not built.

## A 90-second tour

**The problem.** A dispatcher needs a live picture of aircraft they do not operate. Skyhaul is the console in front of a message contract: commands go out, telemetry comes back, and the UI never talks to a drone directly. A simulator stands in for the fleet, so the product and its tests run without aircraft.

**The demo.** A visitor gets a private simulation with no account. The recording drops one drone's link, shows the alert, then asks SkyhaulAI to send a drone across Tel Aviv. The proposal waits for Confirm, and the fleet API accepts the steps once it is pressed. This run is simple mode, the rules parser. Gemini is used when a key is configured and the visitor agrees to send the message to Google ([ADR 0022](docs/adr/0022-skyhaul-ai-chat.md)).

![Visitor demo: link loss, the alert, and a confirmed SkyhaulAI flight](docs/images/visitor-demo.gif)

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

**The tests.** Every check sits at the lowest layer that can prove it. The wide layers run in the [CI workflow](.github/workflows/ci.yml). The top runs on a stack of its own in the [E2E workflow](.github/workflows/e2e.yml).

<!-- test-counts:start -->
| Layer | What it proves | Tool | Tests |
|---|---|---|---:|
| Python unit and contract | Rules, message contracts, concurrency in the simulator | pytest | 1,760 |
| Integration | Real RabbitMQ, PostgreSQL and Redis | pytest, Testcontainers | 271 |
| Web unit | Stores and logic | Vitest | 333 |
| Web components | One test file per component, in a real browser | Vitest browser mode | 937 |
| Test infrastructure | The E2E framework's own code and CI tools | pytest | 790 |
| End to end | Critical and happy flows on the whole stack | pytest, Playwright | 45 |
<!-- test-counts:end -->

[`scripts/count_tests.py`](scripts/count_tests.py) builds the table. Pytest rows are collected and not executed. The Vitest rows are `numTotalTests` from a run, so `it.each` counts every case. `make check` runs `--check` and fails when the table has drifted. CI runs the same check in **Test counts match the README** whenever Python or web files change. `uv run python scripts/count_tests.py --write` refreshes the table. The canary, a test that fails on purpose, is not counted. Copilot evals are a separate scored set, 126 cases in [`tests/evals/cases.json`](tests/evals/cases.json).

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

## How it's built

A team of Claude Code subagents in [`.claude/agents/`](.claude/agents) (product, architect, backend, frontend, automation, QA and security) and project skills in [`.claude/skills/`](.claude/skills) do the work. The skills for [end-to-end tests](.claude/skills/e2e-tests/SKILL.md), [component tests](.claude/skills/web-component-tests/SKILL.md) and [choosing a test layer](.claude/skills/choosing-tests/SKILL.md) are the rules those agents follow. A human approves every merge. On-demand review uses the `pr-review` skill. Workflow: [`CLAUDE.md`](CLAUDE.md). Decisions: [`docs/adr/`](docs/adr).

## What I designed vs. what AI wrote

<!-- The right-hand column is for the owner to write, in his own words, before this is merged. -->

| Topic | What the record says | Notes |
|---|---|---|
| Simulator threading | Three long-lived threads, one jobs-board lock, handlers that do not publish. [ADR 0003](docs/adr/0003-simulator-threading.md) | — |
| Contract-first messages | JSON Schema is the source of truth. Python and TypeScript are generated. One codec encodes and decodes. [ADR 0002](docs/adr/0002-message-contracts.md), [ADR 0005](docs/adr/0005-contract-versioning.md) | — |
| Least privilege | Permissions on every endpoint and socket event. A Postgres role and a RabbitMQ user per service. [ADR 0011](docs/adr/0011-auth-and-roles.md), [ADR 0013](docs/adr/0013-least-privilege-infrastructure.md) | — |
| Visitor sandboxes | One private simulation per visitor, no account. The simulator's control API is not on the public network. [ADR 0019](docs/adr/0019-visitor-sandboxes.md) | — |
| E2E isolation | One long-running stack. Each test gets a namespace and a reset, not a new environment. [ADR 0004](docs/adr/0004-test-isolation.md), [ADR 0009](docs/adr/0009-reset-epochs.md), [ADR 0021](docs/adr/0021-e2e-framework.md) | — |
| SkyhaulAI | The model returns data. The server checks it. Nothing flies until Confirm. Gemini, or the rules parser when Gemini is not eligible. [ADR 0022](docs/adr/0022-skyhaul-ai-chat.md), [ADR 0025](docs/adr/0025-skyhaul-ai-v2.md) | — |
| Where a check lives | The lowest layer that can prove it. [Choosing tests](.claude/skills/choosing-tests/SKILL.md) | — |

## What you can do in the app

- Watch drones move on a live map, with fading trails and home points.
- Send commands (arm, take off, go to, return home, land). Commands the drone is sure to refuse are disabled, with the reason.
- Plan a mission by clicking the map, name it, launch it, follow it, and abort or remove it.
- Handle alerts: acknowledge, remove one or many, send a drone home from a low-battery alert.
- Ask SkyhaulAI, in the visitor demo, for an answer or a flight. Confirm runs it, and the card shows whether the fleet API accepted the step.
- As a visitor, get a private simulation with no sign-up, and break things: drop a link, reject a command, drain a battery.

![Live fleet over Tel Aviv, with the selected drone's telemetry and command form](docs/images/live-fleet.jpg)

| A lost link raises an alert | Missions with live progress |
|---|---|
| ![A drone with a lost link and the alert it raised](docs/images/link-lost.jpg) | ![The missions panel beside the live map](docs/images/missions.jpg) |

## Progress

| Milestone | Scope | Status |
|---|---|---|
| M0 | Foundations: repo, tooling, CI, security guardrails, agent team | Done |
| M1 | Message contracts and the drone simulator, with an MCP server | Done |
| M2 | Fleet backend: API, ingestor, PostgreSQL, Redis, realtime | Done |
| M3 | Dispatcher UI: live map, commands, missions, alerts, sessions | Done |
| M3b | Visitor demo: a private simulation per visitor, fault buttons, idle expiry | Done, runs locally |
| M4 | End-to-end test framework: isolated stack, Playwright, Allure, quarantine | Done |
| M5 | SkyhaulAI: Gemini with a rules fallback, confirmation, memory, evals | Done |
| M5b | Console v2: mission names and removal, fleet, alerts and logs pages | Done |
| M6 | AI failure triage | Plan only ([`docs/product/m6-failure-triage.md`](docs/product/m6-failure-triage.md)) |
| M7 | Public demo deployment | Not started |

M5's evals score fake model replies on every pull request and Gemini on a schedule ([`.github/workflows/copilot-evals.yml`](.github/workflows/copilot-evals.yml)). There is no deployment manifest for M7.

## Run it

Docker, [uv](https://docs.astral.sh/uv/), Node 26, pnpm, gitleaks and pre-commit.

```sh
make setup                 # once: Python, the web app, git hooks
make env && make up        # secrets, then Postgres, RabbitMQ, Redis, the API, the ingestor, SkyhaulAI
make sim && make seed && make web
```

The UI is at <http://localhost:5173>. `make check` is lint, types, tests, the coverage gates and the test-count check. `make down` stops the stack and keeps the data.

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
