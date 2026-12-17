from tests.client.base import ApiBase
from tests.client.models import Alert
from tests.client.routes import LIST_ALERTS


class AlertsApi(ApiBase):
    def list(self, *, drone_id: str) -> tuple[Alert, ...]:
        """The drone's alerts that nobody removed, newest first. Always filtered to one
        drone: the tests that run beside this one raise alerts of their own."""
        page = self._get(LIST_ALERTS, query={"drone_id": drone_id, "limit": 200})
        return tuple(Alert.model_validate(item) for item in page["items"])
