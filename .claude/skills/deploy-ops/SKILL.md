---
name: deploy-ops
description: How to deploy, check, roll back and read the traffic of the public Skyhaul demo (GCP VM behind a Cloudflare Tunnel), and the safety rules for it. Use whenever you deploy a commit, look at the demo host, change Cloudflare settings, add or rotate a production secret, or answer a question about the demo's visitors, analytics or costs.
---

# Operating the public demo

The runbook is [`docs/operations/deploy.md`](../../../docs/operations/deploy.md): what runs, `make prod-*`, rollback and secret rotation. The reasons are in [ADR 0027](../../../docs/adr/0027-public-demo-hosting.md) and [`m7-deploy.md`](../../../docs/architecture/m7-deploy.md). This skill adds how an agent reaches the host, what it may do there, and how to read traffic without leaking anything.

## The rules

1. **Deploy only when the owner says so, in this conversation.** A merge is not a request to deploy. Approval for one deploy does not cover the next.
2. **Never read, print, copy or `cat` a `.env` file**: not on the laptop, not on the host, not in a worktree. Not even `ls -la .env` or `grep NAME .env`. To learn whether a setting is set, read the running container's environment and mask the value (below).
3. **The owner puts secrets in place.** Tunnel token, Gemini key, Turnstile secret, database passwords: the owner edits `/opt/skyhaul/.env` on the host with an editor. Never ask for a secret in chat, never put one in a command line (shell history keeps it), never write one to a file.
4. **Never print a visitor's IP address, user id, email, cookie or token.** Analytics are counts. If one address must be told apart from another, mask it (`203.0.113.x`, or a short hash), and say which one is the owner's only if the owner confirms it.
5. **Nothing identifying goes into the repository** (it is public): no project id, billing id, VM address, IAP range, tunnel id, account email or Cloudflare account details. Discover them with the commands below each time; keep them in the local memory at most.
6. **No destructive command without asking**: `make prod-down`, `docker compose down -v` (deletes the feedback), `docker volume rm`, deleting a VM, a snapshot, a DNS record or a tunnel.
7. Run scripts on the host as the owner's user, print counts only, and delete them afterwards.

## Reaching the host

The VM has no public SSH: it is reached through IAP. Find the instance first:

```sh
gcloud config get-value project          # the demo's project must be active
gcloud compute instances list --format="value(name,zone,status)"
```

Then, with `VM` and `ZONE` from that list:

```sh
gcloud compute ssh "$VM" --zone="$ZONE" --tunnel-through-iap --quiet --command="<command>"
```

- The checkout is `/opt/skyhaul`. `make prod-status` shows the running SHA (`.prod-tag`) and each container's health.
- Container names start with `skyhaul-prod-` (`skyhaul-prod-api-1`, `skyhaul-prod-postgres-1`, ...).
- The API container's filesystem is read-only: `docker cp` into it fails. Run analysis on the host, not in a container.
- To copy a script up: `gcloud compute scp <file> "$VM":/tmp/ --zone="$ZONE" --tunnel-through-iap`, run it with `python3`, then `rm` it.

## Deploying

1. The commit is on `main` and CI is green.
2. Wait for the `Images` workflow of that exact SHA: `gh run list --workflow images.yml --commit <sha>`. The host pulls images by SHA and builds nothing.
3. Read the commits since the running SHA (`git log --oneline <running>..<sha>`): a new migration, a new required setting (the production check names it), or anything the owner must do first (for example a new secret in `.env`).
4. With the owner's go:

   ```sh
   gcloud compute ssh "$VM" --zone="$ZONE" --tunnel-through-iap --quiet \
     --command="cd /opt/skyhaul && git fetch -q && git checkout -q <sha> && make prod-up TAG=<sha>"
   ```

   `prod-up` refuses a config that breaks the production rules (`tools/prod_stack.py check`): read its message, it names the setting, never the value.
5. Check from outside: `curl -sI https://skyhaul.dev/` and `/healthz` answer 200, and the change is visible (a string in the bundle, a header, a page).
6. Rollback: the same command with the previous SHA. Migrations only move forward; read a new one before rolling back over it.

## Checking a setting without reading its value

```sh
docker inspect skyhaul-prod-api-1 --format '{{range .Config.Env}}{{println .}}{{end}}' \
  | grep '^NAME=' | sed -E 's/=.+/=<set>/; s/=$/=<empty>/'
```

Only `<set>` or `<empty>` reaches the output. Never drop the `sed`.

## Databases

```sh
docker exec -i skyhaul-prod-postgres-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' <<'SQL'
select action, count(*) from audit_log where ts > now() - interval '1 day' group by 1 order by 2 desc;
SQL
```

- The SQL goes on stdin; the credentials stay inside the container.
- Select counts and aggregates. Never select `ip`, `actor_user_id`, emails, tokens or feedback text into the output unless the owner asks for one specific row.
- Useful facts: `audit_log` has `id, actor_user_id, action, target_type, target_id, outcome, ip, ts, data`; the time column is `ts`. Actions worth counting: `auth.visitor` (a visitor session), `sandbox.start`, `sandbox.stop`. The reaper deletes stopped sandboxes and visitor users, so the audit log is the history. Sandbox namespaces store no telemetry rows.

## Traffic and analytics

- **Cloudflare dashboard** (owner's view): Analytics for the zone, and AI Crawl Control for crawlers.
- **nginx access log** (`docker logs skyhaul-prod-web-1`): the last quoted field is the real client address. Lines with an empty address are the container's own healthcheck (about 6,000 a day): drop them.
- A useful brief: distinct browser addresses per day (count, not list), how many on phones (user agent), visitor sessions (`auth.visitor`), simulations started (`POST /sandbox` with 202), chat messages per provider (copilot logs), feedback count. Exclude the owner's address only if the owner confirms which one it is.
- Country is not in the nginx log today. Cloudflare's country header reaches the API and the copilot only behind `EDGE_TOKEN`.

## Cloudflare

- **Tunnel**: Zero Trust, Networks, Tunnels. The public hostname routes to `http://web:8080`. The token is the owner's, in `.env` as `TUNNEL_TOKEN`.
- **Bots**: AI Crawl Control blocks the "AI Crawler" category. Not recommended: Bot Fight Mode (it can challenge the API's own calls) and country blocks (recruiters travel).
- **Turnstile** (the human check before a visitor's simulation starts, issue #314): a widget for the demo hostname, mode Managed, no pre-clearance. Its site key is public; its secret key is the owner's. Both go in `.env` as `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`; the production check refuses the named tunnel without them.
- **Map tiles**: Stadia Maps answers 401 on a domain that is not listed in the owner's Stadia property.

## Costs

The VM runs on a GCP free trial with a budget alert the owner set in the console. A daily snapshot schedule keeps 7 days. Before adding anything that costs money (a bigger VM, a load balancer, a paid API), ask the owner.

## Before you finish

- [ ] Deployed only with the owner's go, and checked from outside afterwards.
- [ ] No `.env` read; settings checked through `docker inspect` with the value masked.
- [ ] Output holds counts, masked addresses at most, no tokens, emails or user ids.
- [ ] Nothing identifying written to the repository, an issue, a PR or a commit message.
- [ ] Scripts copied to the host are deleted.
