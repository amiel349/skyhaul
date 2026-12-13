"""The one place that decides a request's client ip, for rate limits and audit entries.

Without a trusted edge it is the socket peer (``REMOTE_ADDR``). ``X-Forwarded-For``,
``Forwarded`` and similar headers are never read: any client can set them.

Behind the public demo's edge (ADR 0027, ``TRUSTED_EDGE=cloudflare``) the socket peer is nginx,
so the address comes from ``X-Skyhaul-Client-IP``, which nginx sets from Cloudflare's
``CF-Connecting-IP``. Every container on the internal networks can reach the API directly, so
the header counts only with nginx's secret in ``X-Skyhaul-Edge``. Without it, or with a value
that is not an address, the client is unknown: never the socket peer, which would be nginx for
everyone.
"""

from __future__ import annotations

import hmac
import ipaddress

from flask import current_app, request

EDGE_HEADER = "X-Skyhaul-Edge"
CLIENT_IP_HEADER = "X-Skyhaul-Client-IP"


def client_ip() -> str | None:
    """The client address of the current request, or None if the server does not know it."""
    config = current_app.extensions["skyhaul.config"]
    if not config.trusted_edge:
        return request.remote_addr or None
    if not hmac.compare_digest(
        request.headers.get(EDGE_HEADER, "").encode(), config.edge_token.encode()
    ):
        return None
    try:
        return str(ipaddress.ip_address(request.headers.get(CLIENT_IP_HEADER, "").strip()))
    except ValueError:
        return None
