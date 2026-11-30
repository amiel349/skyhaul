# SKYHAUL_ENV picks the environment: dev (default) or prod. In dev, an optional git-ignored .env.dev is
# layered over .env (later files win) and `make up` also starts the dev-only dev-admin service.
SKYHAUL_ENV ?= dev
DEV_ENV_FILE := $(if $(filter dev,$(SKYHAUL_ENV)),$(wildcard .env.dev))
COMPOSE := docker compose --env-file .env $(addprefix --env-file ,$(DEV_ENV_FILE)) -f deploy/compose.yaml

.PHONY: help setup env up web sim seed down down-volumes logs ps lint typecheck test web-components web-tests-check test-integration test-infra e2e-setup e2e-up e2e e2e-flaky e2e-down contracts contracts-check openapi openapi-check migrate check secrets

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
	uv run --group e2e mypy tests tools
	cd web && pnpm typecheck

test: ## Run unit, contract and concurrency tests
	uv run pytest -m "not integration"
	cd web && pnpm test

web-components: ## Run the web component tests in headless Chromium (pnpm exec playwright install chromium once)
	cd web && pnpm test:components

web-tests-check: ## Fail if a web .vue file has no sibling test file
	cd web && pnpm check:tests

test-integration: ## Run integration tests (needs Docker for Testcontainers)
	uv run pytest -m integration

# The E2E stack (ADR 0021) is its own compose project, skyhaul-e2e, with its own ports, volumes
# and secrets (.env.e2e). tools/e2e_stack.py owns the project name, so no make or shell variable
# can aim these targets at the dev stack.
E2E_STACK := python3 tools/e2e_stack.py
WORKERS ?= 4
# The per-test timeout comes from tests/infra/timeouts.py. To watch the browser while debugging:
# make e2e HEADED=1 SLOWMO=300 WORKERS=1 ARGS="-k sign_in"
E2E_BROWSER = $(if $(filter 1,$(HEADED)),--headed) $(if $(SLOWMO),--slowmo $(SLOWMO))
E2E_PYTEST = uv run --group e2e pytest tests/api tests/ui -n $(WORKERS) --dist loadgroup $(E2E_BROWSER) $(ARGS)
E2E_FRESH = $(filter 1,$(FRESH))

e2e-setup: ## Install the Chromium that the E2E suite pins (once, and after a Playwright update)
	uv run --group e2e playwright install chromium

e2e-up: ## Start the isolated E2E stack beside the dev stack (FRESH=1 empties it first)
	$(if $(E2E_FRESH),$(E2E_STACK) fresh)
	$(E2E_STACK) up

e2e: ## Run the E2E suite, 4 workers (FRESH=1: new stack first; E2E_RETRIES=1: up to 3 attempts)
	$(if $(E2E_FRESH),$(E2E_STACK) fresh && $(E2E_STACK) up)
	rm -rf e2e-results/artifacts/main
	$(E2E_STACK) run -- $(E2E_PYTEST) --skyhaul-set=main --skyhaul-artifacts=e2e-results/artifacts/main \
		--skyhaul-results=e2e-results/main.json --alluredir=allure-results/main --clean-alluredir

e2e-flaky: ## Run only the tests quarantined as flaky
	rm -rf e2e-results/artifacts/flaky
	$(E2E_STACK) run -- $(E2E_PYTEST) --skyhaul-set=flaky --skyhaul-artifacts=e2e-results/artifacts/flaky \
		--skyhaul-results=e2e-results/flaky.json --alluredir=allure-results/flaky --clean-alluredir

e2e-down: ## Stop the E2E stack (FRESH=1 also deletes its database and secrets)
	$(E2E_STACK) $(if $(E2E_FRESH),fresh,down)

test-infra: ## Unit-test the E2E framework itself (no stack, no browser)
	uv run --group e2e pytest tests/infra_tests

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

check: lint typecheck test test-infra web-components web-tests-check contracts-check openapi-check secrets ## Run everything CI runs (except integration)
