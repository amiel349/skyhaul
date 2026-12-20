from tests.client.base import ApiBase
from tests.client.models import Alert, AlertCount, AlertPage, AlertRemoval
from tests.client.routes import ACK_ALERT, LIST_ALERTS, REMOVE_ALERT, REMOVE_ALERTS


class AlertsApi(ApiBase):
    """Every listing is filtered to one drone, as the tests that run beside this one raise
    alerts of their own; only ``page`` lists every drone's, for the isolation walk. A bulk
    removal takes the same filters, or ``everything=True`` for the contract's ``all: true``
    (every alert the caller can see)."""

    def list(
        self, *, drone_id: str, severity: str | None = None, open: bool | None = None
    ) -> tuple[Alert, ...]:
        """The drone's alerts that nobody removed, newest first (up to 200)."""
        return self.page(drone_id=drone_id, severity=severity, open=open, limit=200).items

    def page(
        self,
        *,
        drone_id: str | None = None,
        severity: str | None = None,
        open: bool | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> AlertPage:
        """One page of the drone's alerts (every drone's without ``drone_id``), newest first.
        ``severity`` is sent as given, so a test can send one the API does not know."""
        query = _query(
            drone_id=drone_id,
            severity=severity,
            open=None if open is None else str(open).lower(),
            limit=limit,
            cursor=cursor,
        )
        return AlertPage.model_validate(self._get(LIST_ALERTS, query=query))

    def acknowledge(self, alert_id: str) -> Alert:
        return Alert.model_validate(self._post(ACK_ALERT, expect=200, alert_id=alert_id))

    def remove(self, alert_id: str) -> None:
        """Removes the alert for everyone; an alert removed before is the same 204."""
        self._delete(REMOVE_ALERT, alert_id=alert_id)

    def remove_matching(
        self,
        *,
        drone_id: str | None = None,
        severity: str | None = None,
        open: bool | None = None,
        everything: bool = False,
        expected: int | None = None,
    ) -> AlertRemoval:
        """Removes the newest matching alerts, up to the cap. ``expected`` is the count the
        user confirmed: the API removes nothing (409) when the match changed since."""
        body = _removal(drone_id, severity, open, everything=everything)
        if expected is not None:
            body["expected"] = expected
        return AlertRemoval.model_validate(self._post(REMOVE_ALERTS, body, expect=200))

    def count_matching(
        self,
        *,
        drone_id: str | None = None,
        severity: str | None = None,
        open: bool | None = None,
        everything: bool = False,
    ) -> AlertCount:
        """A dry run of ``remove_matching``: nothing is removed."""
        body = _removal(drone_id, severity, open, everything=everything)
        body["dry_run"] = True
        return AlertCount.model_validate(self._post(REMOVE_ALERTS, body, expect=200))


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
