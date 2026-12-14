# M7 · Deploying the public demo

The plan behind [ADR 0027](../adr/0027-public-demo-hosting.md). Owner decisions of 2026-12-13: Google Cloud free trial, e2-medium in `us-central1` for 90 days, a cap of 20 drones (raised to 40 on 2026-12-14, ADR 0027), Cloudflare Tunnel, the country from `CF-IPCountry`, Gemini's free tier at launch, and the domain bought last.

## What runs where

```
visitor ──https──▶ Cloudflare ──tunnel (outbound from the VM)──▶ cloudflared ──▶ web (nginx :8080)
                                                                                 ├─ /api/v1/copilot/ ─▶ copilot
                                                                                 ├─ /api/, /socket.io/ ─▶ api
                                                                                 └─ /  static files
api ─▶ postgres, redis, rabbitmq, drone-sim-demo (internal network)      ingestor ─▶ rabbitmq, postgres
```

One Compose project, `skyhaul-prod`: `deploy/compose.yaml` plus a new `deploy/compose.prod.yaml` overlay. The overlay:

- adds `web` (the image the E2E stack already builds from `deploy/web/Dockerfile`) and the tunnel: `cloudflared` with the named tunnel's token (profile `named`) or `cloudflared-quick` for the rehearsal's temporary URL (profile `quick`), both pinned by digest. nginx vouches for whatever `CF-*` headers reach it, so only `cloudflared` may reach `web`: `web` joins a `tunnel` network shared only with `cloudflared`, and a `proxy` network shared only with `api` and `copilot`, and no other. The ingestor, the simulator and the data stores cannot reach `web`. The merged-config check also asserts these memberships;
- removes every `ports:` entry with `ports: !reset []` on each service that has one. Leaving `ports:` out of an overlay, or writing `ports: []`, keeps the base file's ports (Compose merges lists); only `!reset` removes them;
- sets `image:` to `ghcr.io/<owner>/skyhaul-<service>:<tag>` and drops `build:`;
- turns on the demo: `SANDBOX_ENABLED=true`, the `demo` profile, `SANDBOX_MAX_DRONES_TOTAL=40`, `AUTH_COOKIE_SECURE=true`, `TRUSTED_EDGE=cloudflare`;
- sets `restart: unless-stopped`, a memory limit per container, and log rotation (`json-file`, 10 MB × 3).

The VM: Debian 12, Docker Engine and the Compose plugin, a 20 GB balanced disk. Firewall: no ingress from the internet; SSH only through IAP (`gcloud compute ssh --tunnel-through-iap`).

## The trusted edge

Today `client_ip()` is the socket peer and the copilot treats every country as unknown. Every container on the default network (migrations, ingestor, broker setup) and the demo simulator can reach the API directly, so the API cannot trust a header because of where the request came from. nginx proves it with a secret instead. With `TRUSTED_EDGE=cloudflare` and `EDGE_TOKEN` set:

| Where | What changes |
|---|---|
| `deploy/web/nginx.conf` | Every proxied location sets `X-Skyhaul-Client-IP`, `X-Skyhaul-Country` and `X-Skyhaul-Edge` from three variables that are blank by default, so a copy the client sent never passes. The image starts `nginx` directly (no entrypoint script renders templates), so the production values come from a snippet mounted at run time: `make prod-up` writes `/etc/skyhaul/edge.conf`, outside the checkout, from `EDGE_TOKEN` in `.env` (`sudo tools/prod_stack.py edge-conf`: `set $skyhaul_client_ip $http_cf_connecting_ip;` and so on, with the token), owned by root, group 101 (nginx's), mode 640. For the rehearsal on a Mac it is the user's own file in `~/.skyhaul`, mode 600: Docker Desktop opens a bind mount as the Mac user, who is not in group 101. The E2E stack mounts nothing, so the variables stay blank. The `X-Forwarded-*` headers stay blank. |
| `skyhaul_api/client_ip.py` | Per-address rate limits count an IPv6 client by its /64 and an IPv4-mapped address as its IPv4 address (`client_network()`); the audit log keeps the full address. Reads `X-Skyhaul-Client-IP` only when the setting is on and `X-Skyhaul-Edge` matches `EDGE_TOKEN` (`hmac.compare_digest`). A wrong or missing token, or a malformed address, gives `None` (the limits' shared "unknown" bucket), never the socket peer. Every per-address rate limit and the audit log use this function. The setting on without a token is a startup error. |
| copilot | A `country()` helper reads `X-Skyhaul-Country` under the same two conditions: two capital letters, otherwise unknown. Eligibility for Gemini: a country on Google's available-regions list for the Gemini API, minus the EEA, the UK and Switzerland. The list lives in the copilot as data, with its source URL and the date it was copied. `XX`, `T1` and anything not on the list get rules. `COPILOT_GEMINI_COUNTRIES` (a list, empty by default) narrows it further; the demo sets `IL` (2026-12-14). `COPILOT_ALLOW_UNKNOWN_COUNTRY` stays for dev and E2E only: with `TRUSTED_EDGE` set the copilot refuses to start if it is on. The EEA's EU outermost regions (AX, GF, GP, MQ, RE, YT, MF) are excluded with the rest. |
| CI, the Compose job | Renders the merged production config (`docker compose -f compose.yaml -f compose.prod.yaml --profile demo config --format json`) and fails if any service publishes a port. Reading the overlay file alone would miss the base file's ports. |

Tests: unit tests for both helpers (switch off; switch on with the right token, a wrong token, no token, a malformed value), the copilot's eligibility table (an allowed country, an EEA country, the UK, a country not on Google's list, `XX`, `T1`), and one integration test per service through the real app factory, including a direct request with forged headers and no token. The E2E stack keeps the switch off; no E2E change.

## Images

A new workflow, `images.yml`, runs on every push to `main`: it builds `api` (also used by `migrate` and `broker-init`), `copilot`, `ingestor`, `drone_sim` and `web` and pushes them to GHCR with two tags, the commit SHA and `main`. Its permissions are `contents: read` (checkout) and `packages: write`, nothing else. GHCR creates a new package as **private**, even for a public repo: after the first run the owner sets each of the five packages to public once (package settings, Change visibility), so the VM pulls without a login. The runbook lists this step. Deploying is choosing a SHA; rolling back is choosing the previous one.

## Secrets

On the VM, in `/opt/skyhaul/.env` (mode 600, owned by the deploy user), generated there by `scripts/gen-env.sh`. The owner adds two values over SSH:

- `TUNNEL_TOKEN`: from the Cloudflare dashboard, for the named tunnel;
- `GEMINI_API_KEY`: from a Google Cloud project with **no billing account**, so the free tier can never become a charge.

`EDGE_TOKEN` is generated with the others by `gen-env.sh` (a new entry, 32 random bytes).

Nothing secret goes through CI, git or the laptop. A rotated value is edited on the VM and the affected containers restarted.

## The admin account

`ensure-admin` refuses to run outside the dev profile, on purpose. Production needs one admin, to read feedback. The existing `flask skyhaul bootstrap --admin-email ...` does it: it reads the password from standard input (never an argument or an env var), refuses an email that exists, checks the password rules (12 to 1024 characters), and writes an audit entry. The owner runs it once over SSH with `make prod-admin EMAIL=...`, which reads the password with echo off and pipes it into the command.

## Operating it

New Make targets, run on the VM (documented in `docs/operations/deploy.md`):

| Target | Does |
|---|---|
| `make prod-up TAG=<sha>` | Write the edge snippet, check the rendered config (`tools/prod_stack.py check`, the same check as CI), pull the images of that tag, run migrations, start or update everything, wait for health |
| `make prod-down` | Stop everything; data stays in the volumes |
| `make prod-status` | Containers, health, memory, the tag running |
| `make prod-logs SERVICE=api` | Recent logs of one service |
| `make prod-admin EMAIL=<email>` | Create the admin who reads feedback (see above) |

Backups: a daily snapshot of the VM's disk, kept 7 days (a snapshot schedule on the disk). Only feedback is worth keeping; everything else is demo data.

Watching it: Cloudflare's dashboard for traffic; a free Google Cloud uptime check on the public URL that emails the owner; Docker restarts a container that exits (`restart: unless-stopped`). It does not restart one that is only unhealthy: the uptime check is what catches a hang.

Cost on the trial: about $25 a month for the VM, disk and snapshots: about $80 of the $300 for 90 days. A budget alert at $50 and $150 emails the owner.

## Order of work

| Step | Who | Proves |
|---|---|---|
| 1. This note and ADR 0027 | architect | The owner approves the plan |
| 2. Trusted edge PR: nginx variables and the edge token, `client_ip`, copilot country and the regions list, `EDGE_TOKEN` in `.env.example` (so `gen-env.sh` fills it), threat model rows | backend | Unit and integration tests; nothing changes with the switch off |
| 3. Production PR: `compose.prod.yaml` (with `!reset` ports and the `tunnel` network), `cloudflared`, `images.yml`, Make targets, runbook, the merged-config port check | automation | `docker compose config` of the overlay in CI; images pushed from `main` |
| 4. Rehearsal on the laptop with a quick tunnel (`cloudflared tunnel --url http://web:8080`): a temporary `trycloudflare.com` URL, no account, no domain | owner + automation | The whole site from a phone on mobile data: visitor demo, copilot rules, feedback, admin page, the country seen by the server |
| 5. Open the Google Cloud trial, create the VM, `make prod-up`, a named tunnel | owner + automation | The same checks on the VM; the 90 days start here |
| 6. Buy the domain, point the tunnel's hostname at it | owner | The site on its own name |

Steps 2 and 3 can run in parallel. Step 4 needs both.

## Open questions for the owner

1. **Region.** `us-central1` is in the free-trial and always-free lists. A region nearer most visitors would be a little faster; it changes nothing else.
2. **Who may use Gemini.** The plan follows Google's free-tier terms (not the EEA, UK, Switzerland). A stricter list is a one-line change.
3. **After 90 days.** Let it stop; or trim the stack to fit the always-free e2-micro (a separate piece of work, decided later).
4. **Google's terms for Gemini.** They limit the API to professional or business purposes and exclude services likely to be used by people under 18. The visitor already confirms they are 18 or older before Gemini is used. *Decided by the owner on 2026-12-13: use Gemini at launch.*
