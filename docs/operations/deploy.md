# Running the public demo

How to rehearse, deploy, update and run the public demo. The plan and its reasons are in [ADR 0027](../adr/0027-public-demo-hosting.md) and [the M7 design note](../architecture/m7-deploy.md). Everything here runs on the demo host (or, for the rehearsal, the laptop) from a checkout of this repository.

## What runs

`deploy/compose.yaml` plus `deploy/compose.prod.yaml`, project `skyhaul-prod`, with the `demo` profile and one tunnel profile:

| Profile | Tunnel | For |
|---|---|---|
| `named` (default) | `cloudflared` with `TUNNEL_TOKEN`: the demo's own hostname | The VM |
| `quick` | `cloudflared-quick`: a temporary `trycloudflare.com` URL, no account | The rehearsal |

Nothing is published on the host. `cloudflared` dials out to Cloudflare and is the only container that can reach `web`. The images are pulled from GHCR at one commit SHA; nothing is built on the host. `make prod-up` refuses to start a config that breaks any of these rules (`tools/prod_stack.py check`, which CI also runs).

| Target | Does |
|---|---|
| `make prod-up TAG=<sha>` | Writes the edge snippet, checks the config, pulls the images of that commit, migrates, starts or updates everything and waits for health. Records the SHA in `.prod-tag` |
| `make prod-status` | The SHA of the last good `prod-up`, each container's image, state and health, memory and CPU |
| `make prod-logs SERVICE=api` | The last 200 log lines of one service |
| `make prod-admin EMAIL=<email>` | Creates the admin who reads feedback. Asks for the password with echo off |
| `make prod-down` | Stops everything. The database stays in its volume |

Add `PROD_TUNNEL=quick` to `prod-up` for the rehearsal's tunnel.

## Once: the images

`images.yml` builds `skyhaul-api`, `skyhaul-copilot`, `skyhaul-ingestor`, `skyhaul-drone-sim` and `skyhaul-web` from every commit on `main` and pushes them to `ghcr.io/<owner>/`, tagged with the commit SHA and `main`.

GHCR creates each new package as **private**. After the first run, open each of the five packages on GitHub (your profile, Packages, the package, Package settings), and under Change visibility choose Public. The host then pulls without a login. Do this once; later pushes keep the setting.

## Step 4: the rehearsal on the laptop

A whole run of the site from the laptop, reachable from a phone, with no account and no domain.

1. Pick a commit of `main` whose Images run is green: `gh run list --workflow images.yml --branch main --limit 5`.
2. A separate checkout of that commit, so the dev `.env` is not used:
   ```sh
   git worktree add ../skyhaul-rehearsal <sha> && cd ../skyhaul-rehearsal
   ./scripts/gen-env.sh            # .env with fresh secrets, EDGE_TOKEN included
   ```
   Add `GEMINI_API_KEY=` with the key from the Google Cloud project that has **no billing account** (open `.env` in an editor; never `echo` a key, the shell keeps a history). Without it the copilot answers with rules.
3. `make prod-up TAG=<sha> PROD_TUNNEL=quick`. On a Mac the edge snippet goes to `~/.skyhaul/edge.conf`, your own file, mode 600: Docker Desktop opens a bind mount as you and shows the file to nginx as nginx's own. (On Linux it is `/etc/skyhaul/edge.conf`, root's, group 101, mode 640, written with `sudo`.)
   The Skyhaul images are `linux/amd64` only, and the overlay names that platform for them, so on an Apple-silicon Mac Docker runs those five under emulation while Postgres, RabbitMQ, Redis and cloudflared run natively. (Forcing everything to amd64, with `DOCKER_DEFAULT_PLATFORM`, crashes Redis under QEMU.) Emulated, the simulator uses a whole core and its drones may lag: judge movement on the VM, not here.
4. The URL: `make prod-logs SERVICE=cloudflared-quick`, the line with `trycloudflare.com`.
5. From a phone **on mobile data**, check what the design note's step 4 lists: the visitor demo starts by itself, the copilot answers (Gemini where the country allows, rules otherwise), feedback can be sent, and after `make prod-admin EMAIL=<email>` the admin page shows it. The server's view of the visitor: the audit log's address of a failed sign-in is the phone's, not nginx's.
6. `make prod-down`, then remove the worktree and `~/.skyhaul/edge.conf`.

## Step 5: the VM

Opening the Google Cloud trial starts its 90 days: do it only when the rehearsal passed.

1. A project for the demo, and a **separate** project with no billing account for the Gemini key.
2. A network with no open ingress. A custom VPC starts with none; the only rule lets SSH in from Google's IAP range:
   ```sh
   gcloud compute networks create skyhaul --subnet-mode=auto
   gcloud compute firewall-rules create skyhaul-iap-ssh --network=skyhaul \
     --direction=INGRESS --allow=tcp:22 --source-ranges=35.235.240.0/20
   ```
   Do not use the `default` network: it allows SSH, RDP and ICMP from anywhere.
3. The VM: Debian 12, e2-medium, `us-central1`, a 20 GB balanced disk, on that network. It keeps an ephemeral external address for its outbound traffic (images, the tunnel, Gemini); the firewall lets nothing in.
   ```sh
   gcloud compute instances create skyhaul-demo --zone=us-central1-a --machine-type=e2-medium \
     --network=skyhaul --image-family=debian-12 --image-project=debian-cloud \
     --boot-disk-size=20GB --boot-disk-type=pd-balanced
   gcloud compute ssh skyhaul-demo --zone=us-central1-a --tunnel-through-iap
   ```
4. On the VM: Docker Engine with the Compose plugin (Docker's Debian instructions), `git`, `make` and `python3`. Add your user to the `docker` group and log in again.
5. The checkout and the secrets, in `/opt/skyhaul`:
   ```sh
   sudo mkdir -p /opt/skyhaul && sudo chown "$USER" /opt/skyhaul
   git clone https://github.com/<owner>/skyhaul.git /opt/skyhaul && cd /opt/skyhaul
   ./scripts/gen-env.sh      # mode 600
   ```
   Then add two lines to `.env` with an editor: `TUNNEL_TOKEN=` (step 6) and `GEMINI_API_KEY=`.
6. The named tunnel, in the Cloudflare dashboard (Zero Trust, Networks, Tunnels): create a tunnel of type Cloudflared, copy its token into `TUNNEL_TOKEN`, and give it a public hostname whose service is `http://web:8080`. Until the domain is bought (step 6 of the plan), a quick tunnel works here too: `PROD_TUNNEL=quick`.
6a. The human check (issue #314), in the Cloudflare dashboard's account home: Turnstile, Add widget, hostname `skyhaul.dev`, mode Managed, no pre-clearance. Add both keys to `.env` with an editor: `TURNSTILE_SITE_KEY=` (public) and `TURNSTILE_SECRET_KEY=` (secret). `make prod-up` refuses the named tunnel without them. A quick-tunnel rehearsal runs on another host, where a token cannot pass: sign in as the admin there, who is never checked.
7. `git checkout <sha> && make prod-up TAG=<sha>`, then `make prod-admin EMAIL=<email>`.
8. Repeat the rehearsal's checks against the public hostname.
9. Around it, in the Google Cloud console:
   - a snapshot schedule on the disk: daily, kept 7 days (only feedback is worth keeping);
   - budget alerts at $50 and $150 on the demo project's billing account;
   - an uptime check on the public URL that emails you.

## Deploying a new version, and rolling back

```sh
cd /opt/skyhaul
git fetch && git checkout <sha>     # the compose files and tools of that commit
make prod-up TAG=<sha>
```

Rolling back is the same with the previous SHA (`make prod-status` shows the images running).

If `prod-up` fails at the wait, nothing is recorded: `.prod-tag` keeps the last good SHA (or does not exist yet). `make prod-status` and `make prod-logs SERVICE=<name>` still work, to see which container is unhealthy and why. Then fix and run `prod-up` again, or go back with the last good SHA. Migrations only move forward: before rolling back over a commit that added one, read it first.

## Rotating a secret

Edit the value in `/opt/skyhaul/.env` in place (a second line for the same name is refused: Compose would read the last and the edge snippet the first), then `make prod-up TAG=$(cat .prod-tag)`: Compose recreates the containers whose settings changed, and the edge snippet is rewritten from `EDGE_TOKEN`. A database or broker password lives in the volume too, so it needs more than that (`deploy/postgres/initdb.d` runs on an empty volume only).

## Limits worth knowing

- Docker restarts a container that exits (`restart: unless-stopped`), not one that is only unhealthy. The uptime check is what tells you about a container that hangs.
- Logs are kept to 30 MB per container (three files of 10 MB).
- `make prod-down` with the volumes kept is safe. `docker compose down -v` deletes the feedback.
