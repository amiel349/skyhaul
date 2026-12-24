from datetime import datetime

from tests.client.base import ApiBase
from tests.client.models import AuditPage
from tests.client.response import ApiResponse
from tests.client.routes import LIST_AUDIT


class AuditApi(ApiBase):
    def list(
        self,
        *,
        limit: int | None = None,
        cursor: str | None = None,
        since: datetime | None = None,
    ) -> ApiResponse[AuditPage]:
        """One page of the audit log, newest first (admins only)."""
        given = {
            "limit": limit,
            "cursor": cursor,
            "since": since.isoformat() if since else None,
        }
        query = {name: value for name, value in given.items() if value is not None}
        return self._call(LIST_AUDIT, AuditPage, query=query)
