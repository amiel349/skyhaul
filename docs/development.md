# Local development notes

The [README](../README.md) has the one path that starts the app. This page is for a stack that already exists.

## Copilot on another origin

Copilot listens on `127.0.0.1:8001` in development. Vite and the E2E web server forward `/api/v1/copilot/` to it. When Vite targets another stack, set `SKYHAUL_API_URL` to its fleet origin and `SKYHAUL_COPILOT_URL` to its chat origin. For a shared reverse proxy, setting only `SKYHAUL_API_URL` sends both there.

## Secrets added after an environment was generated

Existing dev and E2E environments each need a fresh, separate `COPILOT_REDIS_PASSWORD`. Append it once without changing the other credentials, using the filename for that environment.

```sh
(printf '\nCOPILOT_REDIS_PASSWORD='; openssl rand -hex 32) >> .env
```

An existing E2E environment also needs a `FAKE_LLM_CONTROL_TOKEN` if its generated environment predates the fake LLM.

```sh
(printf '\nFAKE_LLM_CONTROL_TOKEN='; openssl rand -hex 32) >> .env.e2e
```

## Calling Gemini locally

Copilot uses the rules parser unless the visitor has accepted the Google notice and `COPILOT_ALLOW_UNKNOWN_COUNTRY=true` is set. There is no trusted country signal until a public deployment exists, so a local Gemini call needs that flag, a `GEMINI_API_KEY`, and the adult notice. `COPILOT_GEMINI_RPM` and `COPILOT_GEMINI_RPD` can lower the confirmed limits of 9 and 300. The default model is `gemini-3.5-flash-lite`.

## What `make up` runs first

`make up` runs two one-shots before the API and the ingestor start: `migrate` (Alembic, as the schema owner `skyhaul_owner`) and `broker-init` (creates the broker users `skyhaul_api` and `skyhaul_ingestor` and declares the whole RabbitMQ topology). Every service then connects with its own least-privilege Postgres role and broker user (ADR 0013). The API serves REST on `127.0.0.1:8000/api/v1` and Socket.IO namespace `/fleet` on the same port; clients pass the access token as `auth: {token}`.

## Upgrading a stack from before M2 realtime (#29)

Existing stacks need `make down-volumes` once (`docker compose down -v`; plain `make down -v` is make's own version flag). The Postgres roles come from an init script that runs only on a fresh volume, and `.env` needs the new keys (`DB_OWNER_PASSWORD`, `DB_API_PASSWORD`, `DB_INGESTOR_PASSWORD`, `AMQP_API_PASSWORD`, `AMQP_INGESTOR_PASSWORD`).

```sh
make down-volumes     # drops the local database volume (works with an old .env)
rm .env && make env   # new secrets for every key; or add the new keys to .env with your own random values
make up
```

## Dependency audit

The `Dependency audit` workflow (`.github/workflows/dependency-audit.yml`) runs when a lockfile or manifest changes, once a week on main (Mondays) and by hand. It is not a required check: a new advisory turns the weekly run red, not unrelated pull requests.

- **Fails** on any pip-audit finding in the locked runtime dependencies of the Python services, and on a high or critical `pnpm audit --prod` advisory in the web app.
- **Reports only**, in the job summary: developer-only findings on both sides, and moderate or low production web advisories. Some developer alerts have no compatible fix yet (domutils, glob, minimatch 10).
- **Could not check**: when PyPI, OSV or the npm registry does not answer, the job fails with that title. That is neither a finding nor a pass: rerun it.

`scripts/dependency_audit.py` makes the decision from the tools' JSON (their exit codes mix up findings and failed requests). To run it locally:

```sh
uv export --frozen --no-default-groups --no-emit-workspace --no-hashes -q -o /tmp/runtime.txt
uvx pip-audit==2.10.1 -r /tmp/runtime.txt --no-deps --disable-pip --format json -o /tmp/runtime.json
(cd web && pnpm audit --prod --json > /tmp/prod.json)
python3 scripts/dependency_audit.py --python-runtime /tmp/runtime.json --python-all /tmp/runtime.json \
  --node-prod /tmp/prod.json --node-all /tmp/prod.json
```
