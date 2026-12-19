from tests.client.base import ApiBase
from tests.client.models import AuditPage
from tests.client.routes import LIST_AUDIT


class AuditApi(ApiBase):
    def list(self, *, limit: int | None = None, cursor: str | None = None) -> AuditPage:
        """One page of the audit log, newest first (admins only)."""
        given = {"limit": limit, "cursor": cursor}
        query = {name: value for name, value in given.items() if value is not None}
        return AuditPage.model_validate(self._get(LIST_AUDIT, query=query))
