# M7 · Deploying the public demo

The plan behind [ADR 0027](../adr/0027-public-demo-hosting.md). Owner decisions of 2026-12-13: Google Cloud free trial, e2-medium in `us-central1` for 90 days, a cap of 20 drones, Cloudflare Tunnel, the country from `CF-IPCountry`, Gemini's free tier at launch, and the domain bought last.

## What runs where

```
visitor ──https──▶ Cloudflare ──tunnel (outbound from the VM)──▶ cloudflared ──▶ web (nginx :8080)
                                                                                 ├─ /api/v1/copilot/ ─▶ copilot
                                                                                 ├─ /api/, /socket.io/ ─▶ api
                                                                                 └─ /  static files
api ─▶ postgres, redis, rabbitmq, drone-sim-demo (internal network)      ingestor ─▶ rabbitmq, postgres
```

One Compose project, `skyhaul-prod`: `deploy/compose.yaml` plus a new `deploy/compose.prod.yaml` overlay. The overlay:

- adds `web` (the image the E2E stack already builds from `deploy/web/Dockerfile`) and `cloudflared`;
- removes every `ports:` entry: nothing is published on the host;
- sets `image:` to `ghcr.io/<owner>/skyhaul-<service>:<tag>` and drops `build:`;
- turns on the demo: `SANDBOX_ENABLED=true`, the `demo` profile, `SANDBOX_MAX_DRONES_TOTAL=20`, `AUTH_COOKIE_SECURE=true`, `TRUSTED_EDGE=cloudflare`;
- sets `restart: unless-stopped`, a memory limit per container, and log rotation (`json-file`, 10 MB × 3).

The VM: Debian 12, Docker Engine and the Compose plugin, a 20 GB balanced disk. Firewall: no ingress from the internet; SSH only through IAP (`gcloud compute ssh --tunnel-through-iap`).

## The trusted edge

Today `client_ip()` is the socket peer and the copilot treats every country as unknown. With `TRUSTED_EDGE=cloudflare`:

| Where | What changes |
|---|---|
| `deploy/web/nginx.conf` | A `map` drops any `X-Skyhaul-Client-IP` / `X-Skyhaul-Country` the client sent, and sets them from `$http_cf_connecting_ip` / `$http_cf_ipcountry` only when the switch is on (an env-substituted include). The `X-Forwarded-*` headers stay blank. |
| `skyhaul_api/client_ip.py` | Reads `X-Skyhaul-Client-IP` when the setting is on; a missing or malformed value is `None` (the limits' shared "unknown" bucket), never the socket peer. Socket.IO connects use the same function. |
| copilot | A `country()` helper reads `X-Skyhaul-Country` when the setting is on: two capital letters, otherwise unknown. Eligibility for Gemini: a known country outside the EEA, the UK and Switzerland; `XX` and `T1` are unknown. `COPILOT_ALLOW_UNKNOWN_COUNTRY` stays for dev and E2E only. |
| `make test-infra` | Refuses a `ports:` entry in `compose.prod.yaml`, so the headers cannot be forged by skipping Cloudflare. |

Tests: unit tests for both helpers (switch off; switch on with a good, missing and malformed header; a client-sent copy ignored), the copilot's eligibility table, and one integration test per service through the real app factory. The E2E stack keeps the switch off; no E2E change.

## Images

A new workflow, `images.yml`, runs on every push to `main`: it builds `api` (also used by `migrate` and `broker-init`), `copilot`, `ingestor`, `drone_sim` and `web` and pushes them to GHCR with two tags, the commit SHA and `main`. It needs only `packages: write` on `GITHUB_TOKEN`. The packages are public, so the VM pulls without a login. Deploying is choosing a SHA; rolling back is choosing the previous one.

## Secrets

On the VM, in `/opt/skyhaul/.env` (mode 600, owned by the deploy user), generated there by `scripts/gen-env.sh`. The owner adds two values over SSH:

- `TUNNEL_TOKEN`: from the Cloudflare dashboard, for the named tunnel;
- `GEMINI_API_KEY`: from a Google Cloud project with **no billing account**, so the free tier can never become a charge.

Nothing secret goes through CI, git or the laptop. A rotated value is edited on the VM and the affected containers restarted.

## The admin account

`ensure-admin` refuses to run outside the dev profile, on purpose. Production needs one admin, to read feedback. A new CLI command, `flask skyhaul create-admin --email ...`, asks for the password on the terminal (never an argument or an env var), refuses if any admin exists, and writes an audit entry. The owner runs it once over SSH.

## Operating it

New Make targets, run on the VM (documented in `docs/operations/deploy.md`):

| Target | Does |
|---|---|
| `make prod-up TAG=<sha>` | Pull the images of that tag, run migrations, start or update everything, wait for health |
| `make prod-down` | Stop everything; data stays in the volumes |
| `make prod-status` | Containers, health, memory, the tag running |
| `make prod-logs SERVICE=api` | Recent logs of one service |

Backups: a daily snapshot of the VM's disk, kept 7 days (a snapshot schedule on the disk). Only feedback is worth keeping; everything else is demo data.

Watching it: Cloudflare's dashboard for traffic; a free Google Cloud uptime check on the public URL that emails the owner; container health checks restart what fails.

Cost on the trial: about $25 a month for the VM, disk and snapshots: about $80 of the $300 for 90 days. A budget alert at $50 and $150 emails the owner.

## Order of work

| Step | Who | Proves |
|---|---|---|
| 1. This note and ADR 0027 | architect | The owner approves the plan |
| 2. Trusted edge PR: nginx, `client_ip`, copilot country, `create-admin`, threat model rows | backend | Unit and integration tests; nothing changes with the switch off |
| 3. Production PR: `compose.prod.yaml`, `cloudflared`, `images.yml`, Make targets, runbook, the `ports:` check | automation | `docker compose config` of the overlay in CI; images pushed from `main` |
| 4. Rehearsal on the laptop with a quick tunnel (`cloudflared tunnel --url http://web:8080`): a temporary `trycloudflare.com` URL, no account, no domain | owner + automation | The whole site from a phone on mobile data: visitor demo, copilot rules, feedback, admin page, the country seen by the server |
| 5. Open the Google Cloud trial, create the VM, `make prod-up`, a named tunnel | owner + automation | The same checks on the VM; the 90 days start here |
| 6. Buy the domain, point the tunnel's hostname at it | owner | The site on its own name |

Steps 2 and 3 can run in parallel. Step 4 needs both.

## Open questions for the owner

1. **Region.** `us-central1` is in the free-trial and always-free lists. A region nearer most visitors would be a little faster; it changes nothing else.
2. **Who may use Gemini.** The plan follows Google's free-tier terms (not the EEA, UK, Switzerland). A stricter list is a one-line change.
3. **After 90 days.** Let it stop; or trim the stack to fit the always-free e2-micro (a separate piece of work, decided later).
