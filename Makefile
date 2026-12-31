# SKYHAUL_ENV picks the environment: dev (default) or prod. In dev, an optional git-ignored .env.dev is
# layered over .env (later files win) and `make up` also starts the dev-only dev-admin service.
SKYHAUL_ENV ?= dev
DEV_ENV_FILE := $(if $(filter dev,$(SKYHAUL_ENV)),$(wildcard .env.dev))
COMPOSE := docker compose --env-file .env $(addprefix --env-file ,$(DEV_ENV_FILE)) -f deploy/compose.yaml

.PHONY: help setup env up web sim seed down down-volumes logs ps lint typecheck test web-components web-tests-check test-integration test-infra test-sandbox flaky-agent-image flaky-agent e2e-setup e2e-up e2e e2e-flaky e2e-allure-cli e2e-report e2e-gate e2e-down stress copilot-eval contracts contracts-check openapi openapi-check migrate check secrets prod-up prod-down prod-status prod-logs prod-admin

help: ## Show this help
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-17s %s\n", $$1, $$2}'

setup: ## Install Python and web dependencies, the test browser and git hooks
	uv sync
	cd web && pnpm install
	cd web && pnpm exec playwright install chromium
	pre-commit install

env: ## Create .env with generated secrets
	./scripts/gen-env.sh

up: ## Start the local stack (SKYHAUL_ENV=dev default; =prod skips .env.dev and the dev admin)
	$(COMPOSE) up -d --build --wait
# A run, not part of `up --wait`: --wait treats a one-shot that exited as a failure.
	$(if $(filter dev,$(SKYHAUL_ENV)),$(COMPOSE) --profile dev run --rm dev-admin)
	$(if $(filter dev,$(SKYHAUL_ENV)),@echo "Stack is up. UI: run make web in another terminal then open http://localhost:5173. Drones: make sim and make seed.")

web: ## Run the web UI dev server on http://localhost:5173 (needs make up)
	cd web && pnpm dev

sim: ## Start RabbitMQ and the drone simulator with its control API (test profile)
	$(COMPOSE) --profile test up -d --build --wait rabbitmq drone-sim

seed: ## Create a local admin and a few drones (needs make up and make sim)
	python3 scripts/seed.py

down: ## Stop the local stack
	$(COMPOSE) --profile dev --profile test down

# `make down -v` would be make's own -v (--version), so the volume reset has its own target.
# It addresses the stack by project name, not by compose file: the file needs every .env key to
# interpolate, so an .env from before a new key was added would make `down` fail.
down-volumes: ## Stop the local stack and delete its volumes (the database)
	docker compose -p skyhaul down -v --remove-orphans

logs: ## Follow logs of the local stack
	$(COMPOSE) logs -f

ps: ## Show stack status
	$(COMPOSE) ps

lint: ## Lint Python and web code
	uv run ruff check .
	uv run ruff format --check .
	cd web && pnpm lint

typecheck: ## Type-check Python and web code
	uv run mypy
	uv run --group flaky-agent mypy tests tools
	cd web && pnpm typecheck

test: ## Run unit, contract and concurrency tests with the coverage gates (scripts/coverage_floors.toml)
	uv run pytest -m "not integration" --cov --cov-report=term-missing
	uv run coverage json
	uv run python scripts/check_coverage.py
	cd web && pnpm test:coverage

web-components: ## Run the web component tests in headless Chromium (pnpm exec playwright install chromium once)
	cd web && pnpm test:components:coverage

web-tests-check: ## Fail if a web .vue file has no sibling test file
	cd web && pnpm check:tests

test-integration: ## Run integration tests (needs Docker for Testcontainers)
	uv run pytest -m integration

# The E2E stack (ADR 0021) is its own compose project, skyhaul-e2e, with its own ports, volumes
# and secrets (.env.e2e). tools/e2e_stack.py owns the project name, so no make or shell variable
# can aim these targets at the dev stack.
E2E_STACK := python3 tools/e2e_stack.py
WORKERS ?= 4
# Which suites make e2e runs: SUITES=tests/e2e/api for the API tests only.
SUITES ?= tests/e2e/api tests/e2e/ui
# The per-test timeout comes from tests/infra/timeouts.py. To watch the browser while debugging:
# make e2e HEADED=1 SLOWMO=300 WORKERS=1 ARGS="-k sign_in"
E2E_BROWSER = $(if $(filter 1,$(HEADED)),--headed) $(if $(SLOWMO),--slowmo $(SLOWMO))
# CANARY=1 adds tests/canary, which fails on purpose to show what a failure leaves behind.
E2E_CANARY = $(if $(filter 1,$(CANARY)),tests/canary --skyhaul-canary)
E2E_PYTEST = uv run --group e2e pytest $(SUITES) -n $(WORKERS) --dist loadgroup $(E2E_BROWSER) $(ARGS)
E2E_FRESH = $(filter 1,$(FRESH))
# What one run of a set (main or flaky) writes. It is removed first, so nothing of an earlier run
# is reported or uploaded as this one's.
e2e_outputs = e2e-results/artifacts/$(1) e2e-results/approved/$(1) e2e-results/$(1).json allure-results/$(1)
e2e_options = --skyhaul-set=$(1) --skyhaul-artifacts=e2e-results/artifacts/$(1) \
	--skyhaul-approvals=e2e-results/approved/$(1) --skyhaul-results=e2e-results/$(1).json \
	--alluredir=allure-results/$(1) --clean-alluredir

e2e-setup: ## Install the Chromium that the E2E suite pins (once, and after a Playwright update)
	uv run --group e2e playwright install chromium

e2e-up: ## Start the isolated E2E stack beside the dev stack (FRESH=1 empties it first)
	$(if $(E2E_FRESH),$(E2E_STACK) fresh)
	$(E2E_STACK) up

e2e: ## Run the E2E suite, 4 workers (FRESH=1: new stack first; E2E_RETRIES=1: up to 3 attempts)
	$(if $(E2E_FRESH),$(E2E_STACK) fresh && $(E2E_STACK) up)
	rm -rf $(call e2e_outputs,main)
	$(E2E_STACK) run -- $(E2E_PYTEST) $(E2E_CANARY) $(call e2e_options,main)

e2e-flaky: ## Run only the tests quarantined as flaky
	rm -rf $(call e2e_outputs,flaky)
	$(E2E_STACK) run -- $(E2E_PYTEST) $(call e2e_options,flaky)

# What CI does after a run, in the same words. SET is the run to report on: main or flaky.
SET ?= main
ALLURE_HOME ?= e2e-results/allure-cli
E2E_REPORT = e2e-results/report/$(SET)
E2E_REFERENCE = e2e-results/report-reference/$(SET)
E2E_HISTORY = e2e-results/history-cache
E2E_UPLOAD = e2e-results/upload

e2e-allure-cli: ## Download the pinned Allure command line tool (checksum verified; needs Java to run)
	python3 -m tools.allure_report install $(ALLURE_HOME)

e2e-report: ## Make the HTML report of the last run (SET=main|flaky; make e2e-allure-cli once)
	python3 -m tools.allure_report report --cli $(ALLURE_HOME) --results allure-results/$(SET) \
		--out $(E2E_REPORT) --reference $(E2E_REFERENCE) --history $(E2E_HISTORY)

e2e-gate: ## Check everything CI would upload and stage it in e2e-results/upload (needs gitleaks)
	uv run --group e2e python -m tools.upload_gate --staging $(E2E_UPLOAD) \
		--approvals e2e-results/approved/$(SET) --reference $(E2E_REFERENCE) \
		results=e2e-results/$(SET).json report=$(E2E_REPORT) \
		failures=e2e-results/artifacts/$(SET) history=$(E2E_REPORT)/history

e2e-down: ## Stop the E2E stack (FRESH=1 also deletes its database and secrets)
	$(E2E_STACK) $(if $(E2E_FRESH),fresh,down)

# TEST and RUNS reach the tool through the environment, never through the recipe's shell.
stress: ## Run one test many times in a row: make stress TEST=<path::name> RUNS=20
	uv run --group e2e python -m tools.stress

test-infra: ## Unit-test the E2E framework itself (no stack, no browser)
	uv run --group flaky-agent pytest tests/infra_tests

# The flaky-test agent (docs/architecture/m6-flaky-agent.md), by hand and without a model. Needs
# make e2e-up. What it can do: tools/flaky_agent/__main__.py. DO and TEST reach it through the
# environment, never through the recipe's shell.
flaky-agent-image: ## Build the container image that the flaky-test agent runs tests in
	DO=build uv run --group e2e python -m tools.flaky_agent

flaky-agent: ## Reproduce or prove a flaky test in the container: make flaky-agent DO=reproduce TEST=<id>
	uv run --group $(if $(filter fix cases trial,$(DO)),flaky-agent,e2e) python -m tools.flaky_agent

test-sandbox: ## Try to break out of that container (needs make e2e-up flaky-agent-image)
	uv run --group e2e pytest tests/sandbox

copilot-eval: ## Score Copilot against synthetic provider replies
	uv run --locked python -m tests.evals.copilot --mode fake

contracts: ## Regenerate Pydantic models and TS types from contracts/schemas
	uv run python contracts/scripts/generate.py

contracts-check: ## Fail if the generated contracts are out of date
	uv run python contracts/scripts/generate.py --check

OPENAPI_CONTRACT := contracts/openapi/fleet-api.v1.json
SPEC_APP := 'skyhaul_api:create_spec_app()'

# The API TS types (contracts/ts/api) are generated with the other contract types, so
# `make contracts` regenerates them and `make contracts-check` catches their drift.
openapi: contracts ## Regenerate the API TS types from the OpenAPI contract (same as contracts)

openapi-check: ## Fail if the API's exported spec differs from the OpenAPI contract
	uv run flask --app $(SPEC_APP) spec --check --contract $(OPENAPI_CONTRACT)

migrate: ## Run the database migrations of the local stack
	$(COMPOSE) run --rm migrate

secrets: ## Scan the whole git history for secrets
	gitleaks git --redact --no-banner -v

check: lint typecheck test test-infra web-components web-tests-check contracts-check openapi-check secrets copilot-eval ## Run everything CI runs (except integration)

# Production: the public demo on its host (ADR 0027; how to run it: docs/operations/deploy.md).
# Every prod-* target uses deploy/compose.prod.yaml, the demo profile and one tunnel: named (the
# demo's hostname, TUNNEL_TOKEN in .env) or quick (the rehearsal's temporary URL). TAG is a full
# commit SHA whose images images.yml pushed; prod-up records it in .prod-tag for the others.
PROD_IMAGES ?= ghcr.io/amiel349
PROD_TUNNEL ?= named
# On the VM the snippet is root's, readable by nginx's group (101). Docker Desktop on a Mac opens a
# bind mount's source as the Mac user, who is not in that group: there it is the user's own file.
ifeq ($(shell uname -s),Darwin)
PROD_EDGE_CONF ?= $(HOME)/.skyhaul/edge.conf
PROD_EDGE_WRITE = python3 tools/prod_stack.py edge-conf .env $(PROD_EDGE_CONF) --owner-only
else
PROD_EDGE_CONF ?= /etc/skyhaul/edge.conf
PROD_EDGE_WRITE = sudo python3 tools/prod_stack.py edge-conf .env $(PROD_EDGE_CONF)
endif
TAG ?= $(shell cat .prod-tag 2>/dev/null)
# down, ps and logs find the containers by project, whatever their images: a stack whose first
# start failed (no .prod-tag yet) can still be read and stopped.
PROD_COMPOSE = SKYHAUL_IMAGES=$(PROD_IMAGES) SKYHAUL_TAG=$(or $(TAG),none) SKYHAUL_EDGE_CONF=$(PROD_EDGE_CONF) \
	docker compose --env-file .env -f deploy/compose.yaml -f deploy/compose.prod.yaml --profile demo

prod-up: ## Demo host: check, then start or update the demo at TAG=<commit sha>
	@echo "$(TAG)" | grep -qE '^[0-9a-f]{40}$$' || { echo "TAG must be a full commit SHA that images.yml built" >&2; exit 1; }
	@test -z "$$EDGE_TOKEN" || { echo "EDGE_TOKEN is exported in this shell: it would beat .env for Compose but not for nginx's snippet. Unset it." >&2; exit 1; }
	$(PROD_EDGE_WRITE)
	$(PROD_COMPOSE) --profile $(PROD_TUNNEL) config --format json | python3 tools/prod_stack.py check
	$(PROD_COMPOSE) --profile $(PROD_TUNNEL) pull --quiet
	$(PROD_COMPOSE) --profile $(PROD_TUNNEL) up -d --no-build --wait
	@echo "$(TAG)" > .prod-tag
	@echo "The demo runs $(TAG)."

prod-down: ## Demo host: stop the demo (both tunnels); the data stays in the volumes
	$(PROD_COMPOSE) --profile named --profile quick down

prod-status: ## Demo host: the tag of the last good prod-up, each container's image, health and memory
	@echo "Last good prod-up: $(or $(TAG),none yet)"
	@$(PROD_COMPOSE) --profile named --profile quick ps --format 'table {{.Service}}\t{{.Image}}\t{{.Status}}'
	@docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}' \
	  $$($(PROD_COMPOSE) --profile named --profile quick ps -q)

prod-logs: ## Demo host: recent logs of one service: make prod-logs SERVICE=api
	@test -n "$(SERVICE)" || { echo "usage: make prod-logs SERVICE=<service>" >&2; exit 1; }
	$(PROD_COMPOSE) --profile named --profile quick logs --tail 200 $(SERVICE)

# The password is read with echo off and reaches the API's bootstrap command on stdin only: never
# an argument, an environment variable or the shell history.
prod-admin: ## Demo host: create the admin who reads feedback: make prod-admin EMAIL=<email>
	@test -n "$(EMAIL)" || { echo "usage: make prod-admin EMAIL=<email>" >&2; exit 1; }
	@trap 'stty echo' EXIT INT TERM; stty -echo; printf 'Password (12 to 1024 characters): '; \
	  read -r password; stty echo; echo; \
	  printf '%s\n' "$$password" | $(PROD_COMPOSE) exec -T api \
	    flask --app 'skyhaul_api:create_app()' skyhaul bootstrap --admin-email '$(EMAIL)'
