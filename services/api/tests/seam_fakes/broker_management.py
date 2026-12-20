"""HTTP probe for RabbitMQ's management API in broker permission tests."""

import base64
import urllib.error
import urllib.request

from skyhaul_api.broker_init import BrokerInitConfig


def whoami_status(config: BrokerInitConfig, user: str) -> int:
    credentials = f"{user}:{config.passwords[user]}".encode()
    request = urllib.request.Request(
        f"http://{config.host}:{config.management_port}/api/whoami",
        headers={"Authorization": "Basic " + base64.b64encode(credentials).decode()},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            return int(response.status)
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code
