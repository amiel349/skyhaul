from tests.client.answer import Request
from tests.client.base import ApiBase, operation
from tests.client.models import AuditPage
from tests.client.routes import LIST_AUDIT


class AuditApi(ApiBase):
    @operation
    def list(self, *, limit: int | None = None, cursor: str | None = None) -> Request[AuditPage]:
        """One page of the audit log, newest first (admins only)."""
        given = {"limit": limit, "cursor": cursor}
        query = {name: value for name, value in given.items() if value is not None}
        return Request(LIST_AUDIT, AuditPage.model_validate, query=query)
