"""The one place that decides a request's client ip, for rate limits and audit entries.

Today it is the socket peer (``REMOTE_ADDR``) only. ``X-Forwarded-For``, ``Forwarded`` and
similar headers are never read: any client can set them. The trusted tunnel header of the
demo host replaces this in M7 (ADR 0019), here and nowhere else.
"""

from __future__ import annotations

from flask import request


def client_ip() -> str | None:
    """The peer address of the current request, or None if the server does not know it."""
    return request.remote_addr or None
