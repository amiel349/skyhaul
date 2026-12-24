from tests.client.base import ApiBase
from tests.client.models import Alert, AlertCount, AlertPage, AlertRemoval
from tests.client.response import ApiResponse, NoContent
from tests.client.routes import ACK_ALERT, LIST_ALERTS, REMOVE_ALERT, REMOVE_ALERTS


class AlertsApi(ApiBase):
    """Pass ``drone_id`` to every listing, as the tests that run beside this one raise alerts of
    their own; only the isolation walk lists every drone's. A bulk removal takes the same
    filters, or ``everything=True`` for the contract's ``all: true``
    (every alert the caller can see)."""

    def list(
        self,
        *,
        drone_id: str | None = None,
        severity: str | None = None,
        open: bool | None = None,
        limit: int = 200,
        cursor: str | None = None,
    ) -> ApiResponse[AlertPage]:
        """One page of the alerts that nobody removed, newest first. ``severity`` is sent as
        given, so a test can send one the API does not know."""
        query = _query(
            drone_id=drone_id, severity=severity, open=_flag(open), limit=limit, cursor=cursor
        )
        return self._call(LIST_ALERTS, AlertPage, query=query)

    def acknowledge(self, alert_id: str) -> ApiResponse[Alert]:
        return self._call(ACK_ALERT, Alert, alert_id=alert_id)

    def remove(self, alert_id: str) -> ApiResponse[NoContent]:
        """Removes the alert for everyone; an alert removed before is the same 204."""
        return self._call(REMOVE_ALERT, NoContent, alert_id=alert_id)

    def remove_matching(
        self,
        *,
        drone_id: str | None = None,
        severity: str | None = None,
        open: bool | None = None,
        everything: bool = False,
        expected: int | None = None,
    ) -> ApiResponse[AlertRemoval]:
        """Removes the newest matching alerts, up to the cap. ``expected`` is the count the
        user confirmed: the API removes nothing (409) when the match changed since."""
        body = _removal(drone_id, severity, open, everything=everything)
        if expected is not None:
            body["expected"] = expected
        return self._call(REMOVE_ALERTS, AlertRemoval, body=body)

    def count_matching(
        self,
        *,
        drone_id: str | None = None,
        severity: str | None = None,
        open: bool | None = None,
        everything: bool = False,
    ) -> ApiResponse[AlertCount]:
        """A dry run of ``remove_matching``: nothing is removed."""
        body = _removal(drone_id, severity, open, everything=everything)
        body["dry_run"] = True
        return self._call(REMOVE_ALERTS, AlertCount, body=body)


def _removal(
    drone_id: str | None, severity: str | None, open: bool | None, *, everything: bool
) -> dict[str, object]:
    filters = {"drone_id": drone_id, "severity": severity, "open": open}
    body: dict[str, object] = {
        "filter": {name: value for name, value in filters.items() if value is not None}
    }
    if everything:
        body["all"] = True
    return body


def _query(**values: str | int | None) -> dict[str, str | int]:
    """The query parameters that were given."""
    return {name: value for name, value in values.items() if value is not None}


def _flag(value: bool | None) -> str | None:
    return None if value is None else str(value).lower()
