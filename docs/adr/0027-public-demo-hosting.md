# 0027 · Hosting the public demo

Status: proposed · 2026-12-13

Builds on [ADR 0013](0013-least-privilege-infrastructure.md) (least privilege), [ADR 0019](0019-visitor-sandboxes.md) (visitor sandboxes, the trusted tunnel header) and [ADR 0022](0022-skyhaul-ai-chat.md) (Gemini only for an eligible trusted country). Implementation plan: [`docs/architecture/m7-deploy.md`](../architecture/m7-deploy.md).

## Context

The demo must be public at no cost and with no surprise bill. Traffic is unknown: a portfolio site, probably a few visitors a day, sometimes a burst after a link is shared. The whole stack runs in one Docker Compose project today (Postgres, RabbitMQ, Redis, the API, the copilot, the ingestor, the demo simulator), and the E2E stack already serves the built web app behind nginx. Two things exist only as placeholders until there is a real edge: the client IP (`client_ip.py`, today the socket peer) and the visitor's country (Gemini is off for an unknown country).

## Decision

- **One VM, the same Compose project.** A Google Cloud e2-medium (2 shared vCPU, 4 GB) in `us-central1`, on the $300 free trial for 90 days. The trial stops by itself at 90 days or when the credit is spent; nothing is charged unless the account is upgraded. No Kubernetes, no managed database: the demo's data is disposable apart from feedback.
- **No inbound port.** The only way in is a Cloudflare Tunnel: a `cloudflared` container dials out to Cloudflare and forwards to the web container. The VM's firewall allows no ingress from the internet; the owner reaches it with `gcloud compute ssh` through IAP. Nothing is published on the host.
- **The edge headers are trusted, only behind a switch.** Cloudflare overwrites `CF-Connecting-IP` and `CF-IPCountry` on every request. With `TRUSTED_EDGE=cloudflare`, nginx forwards them to the API and the copilot as `X-Skyhaul-Client-IP` and `X-Skyhaul-Country` (any copy the client sent is dropped), and `client_ip()` and the copilot read those. Without the switch (dev, E2E) nothing changes: the socket peer, an unknown country. Because nginx is reachable only through the tunnel, a request cannot skip Cloudflare.
- **Gemini by country.** A country in the EEA, the UK or Switzerland, an unknown country (`XX`), and Tor (`T1`) get the rules parser; every other country may use Gemini after the notice and the age acknowledgement. The free-tier key comes from a Google Cloud project with no billing account, so it can never be charged.
- **Images from CI.** A workflow builds the images on every merge to `main` and pushes them to GitHub's container registry (public, like the repo), tagged with the commit. The VM pulls a chosen tag; it never builds.
- **Secrets stay on the VM.** `scripts/gen-env.sh` generates `.env` on the VM itself. The owner adds the tunnel token and the Gemini key over SSH. No production secret is in git, in CI or on the laptop.
- **Capacity.** At most 20 simulated drones in all (`SANDBOX_MAX_DRONES_TOTAL=20`): four visitors at once, five drones each. Measured on a laptop, the stack uses about 480 MB with 25 drones.
- **The domain last.** The owner buys it once everything works. Until then, a Cloudflare quick tunnel gives a temporary public URL for the rehearsal.

## Consequences

- The site is up only while the VM runs: at most 90 days on the trial. Moving to the always-free e2-micro (1 GB) afterwards needs a smaller stack and is a separate decision.
- One VM is one point of failure. Containers restart by themselves; a dead VM means a manual restart. Acceptable for a demo.
- Cloudflare sees all traffic (TLS ends there). It is the price of having no open port and free TLS, and it is what makes the country and IP trustworthy.
- A misconfiguration that publishes nginx's port would let anyone forge the IP and country headers. The production overlay publishes no port, and a check in `make test-infra` refuses one.
- Rate limits per address become real limits per visitor. Visitors behind one address (an office, a carrier NAT) share them.

## Alternatives considered

- **Cloud Run or another serverless host.** Free at low traffic, but the simulator, RabbitMQ and the WebSocket need long-lived processes; the stack would have to be rebuilt around managed services.
- **The always-free e2-micro from day one.** 1 GB of memory is too little for the whole stack with drones flying; it would need trimming before launch.
- **A port open to the internet with Caddy or Let's Encrypt.** Works, but the IP and country would have to come from somewhere else, and the VM would be scanned all day.
- **Fly.io, Render, Railway.** Free tiers have shrunk or sleep the app; a sleeping app breaks the live fleet.
