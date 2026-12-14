# 0027 · Hosting the public demo

Status: proposed · 2026-12-13

Builds on [ADR 0013](0013-least-privilege-infrastructure.md) (least privilege), [ADR 0019](0019-visitor-sandboxes.md) (visitor sandboxes, the trusted tunnel header) and [ADR 0022](0022-skyhaul-ai-chat.md) (Gemini only for an eligible trusted country). Implementation plan: [`docs/architecture/m7-deploy.md`](../architecture/m7-deploy.md).

## Context

The demo must be public at no cost and with no surprise bill. Traffic is unknown: a portfolio site, probably a few visitors a day, sometimes a burst after a link is shared. The whole stack runs in one Docker Compose project today (Postgres, RabbitMQ, Redis, the API, the copilot, the ingestor, the demo simulator), and the E2E stack already serves the built web app behind nginx. Two things exist only as placeholders until there is a real edge: the client IP (`client_ip.py`, today the socket peer) and the visitor's country (Gemini is off for an unknown country).

## Decision

- **One VM, the same Compose project.** A Google Cloud e2-medium (2 shared vCPU, 4 GB) in `us-central1`, on the $300 free trial for 90 days. The trial stops by itself at 90 days or when the credit is spent; nothing is charged unless the account is upgraded. No Kubernetes, no managed database: the demo's data is disposable apart from feedback.
- **No inbound port.** The only way in is a Cloudflare Tunnel: a `cloudflared` container dials out to Cloudflare and forwards to the web container. `cloudflared` is on a network of its own with `web` only, so it cannot reach the API, the copilot or the data stores. The VM's firewall allows no ingress from the internet; the owner reaches it with `gcloud compute ssh` through IAP. Nothing is published on the host, not even on its localhost.
- **The edge headers are trusted only from nginx, proven by a secret.** Cloudflare overwrites `CF-Connecting-IP` and `CF-IPCountry` on every request. In production nginx forwards them to the API and the copilot as `X-Skyhaul-Client-IP` and `X-Skyhaul-Country`, together with `X-Skyhaul-Edge`: a random token (`EDGE_TOKEN`) that only nginx, the API and the copilot know. Any copy of these headers a client sent is dropped by nginx. The API and the copilot read the client IP and the country only when `TRUSTED_EDGE=cloudflare` is set **and** the request carries the right token (compared in constant time); otherwise the IP is unknown and so is the country. Every other container can reach the API directly (the simulator, the ingestor, the migrations), so the network alone is not the proof: the token is. Without the switch (dev, E2E) nothing changes: the socket peer, an unknown country.
- **Gemini by country.** Gemini is offered only to a country on Google's list of available regions for the Gemini API, minus the EEA, the UK and Switzerland, after the notice and the age acknowledgement. Every other country, an unknown country (`XX`) and Tor (`T1`) get the rules parser. The list is data in the copilot, with its source and the date it was copied, and a test pins a few entries. The free-tier key comes from a Google Cloud project with no billing account, so it can never be charged.
- **Images from CI.** A workflow builds the images on every merge to `main` and pushes them to GitHub's container registry, tagged with the commit. A new package is private even in a public repo: the owner makes each of the five public once, so the VM pulls without credentials. The VM pulls a chosen tag; it never builds.
- **Secrets stay on the VM.** `scripts/gen-env.sh` generates `.env` on the VM itself. The owner adds the tunnel token and the Gemini key over SSH. No production secret is in git, in CI or on the laptop.
- **Capacity.** At most 40 simulated drones in all (`SANDBOX_MAX_DRONES_TOTAL=40`): eight visitors at once, five drones each. Launched at 20; raised on 2026-12-14 after four visitors, two of them crawlers, filled the demo within minutes, while the VM ran 20 drones in 1.6 GB of 3.8 GB at a load under 1.
- **Gemini for Israel only.** Since 2026-12-14 the demo sets `COPILOT_GEMINI_COUNTRIES=IL`: the copilot calls Gemini only for visitors Cloudflare places in Israel, still within Google's regions and the free-tier exclusions. Visitors elsewhere keep the chat with the rules parser, so nobody is blocked and the free quota is spent on the owner's audience. The setting is a list; empty means every allowed country.
- **The domain last.** The owner buys it once everything works. Until then, a Cloudflare quick tunnel gives a temporary public URL for the rehearsal.

## Consequences

- The site is up only while the VM runs: at most 90 days on the trial. Moving to the always-free e2-micro (1 GB) afterwards needs a smaller stack and is a separate decision.
- One VM is one point of failure. Containers restart by themselves; a dead VM means a manual restart. Acceptable for a demo.
- Cloudflare sees all traffic (TLS ends there). It is the price of having no open port and free TLS, and it is what makes the country and IP trustworthy.
- A port published by mistake would expose a service, but could not forge the IP or the country without `EDGE_TOKEN`. A CI check renders the merged production config and fails on any published port.
- `EDGE_TOKEN` is one more secret on the VM. If it leaked, the worst case is a forged IP (spending someone else's limits) or country (Gemini for an excluded region): rotate it and restart nginx, the API and the copilot.
- Google's Gemini API terms also limit use to professional or business purposes and exclude services likely to be used by people under 18. The owner judged that the demo fits and decided on 2026-12-13 to use Gemini at launch; the site still works with the rules parser alone if that changes.
- Rate limits per address become real limits per visitor. Visitors behind one address (an office, a carrier NAT) share them.

## Alternatives considered

- **Cloud Run or another serverless host.** Free at low traffic, but the simulator, RabbitMQ and the WebSocket need long-lived processes; the stack would have to be rebuilt around managed services.
- **The always-free e2-micro from day one.** 1 GB of memory is too little for the whole stack with drones flying; it would need trimming before launch.
- **A port open to the internet with Caddy or Let's Encrypt.** Works, but the IP and country would have to come from somewhere else, and the VM would be scanned all day.
- **Fly.io, Render, Railway.** Free tiers have shrunk or sleep the app; a sleeping app breaks the live fleet.
