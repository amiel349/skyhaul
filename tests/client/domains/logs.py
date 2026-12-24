from tests.client.answer import Request
from tests.client.base import ApiBase, operation
from tests.client.models import CommandLogPage, MissionEventLogPage
from tests.client.routes import LIST_COMMAND_LOG, LIST_MISSION_EVENT_LOG

Query = str | int | None
"""A filter as sent: a test of a bad value passes it as it is (``limit="many"``)."""


class LogsApi(ApiBase):
    """The Logs page's two reads (ADR 0024), admin only: newest first, by keyset cursor."""

    @operation
    def commands(
        self,
        *,
        drone_id: Query = None,
        command_type: Query = None,
        status: Query = None,
        since: Query = None,
        until: Query = None,
        limit: Query = None,
        cursor: Query = None,
    ) -> Request[CommandLogPage]:
        query = _query(
            drone_id=drone_id,
            type=command_type,
            status=status,
            since=since,
            until=until,
            limit=limit,
            cursor=cursor,
        )
        return Request(LIST_COMMAND_LOG, CommandLogPage.model_validate, query=query)

    @operation
    def mission_events(
        self,
        *,
        mission_id: Query = None,
        drone_id: Query = None,
        kind: Query = None,
        since: Query = None,
        until: Query = None,
        limit: Query = None,
        cursor: Query = None,
    ) -> Request[MissionEventLogPage]:
        query = _query(
            mission_id=mission_id,
            drone_id=drone_id,
            kind=kind,
            since=since,
            until=until,
            limit=limit,
            cursor=cursor,
        )
        return Request(LIST_MISSION_EVENT_LOG, MissionEventLogPage.model_validate, query=query)


def _query(**values: Query) -> dict[str, str | int]:
    """The filters that were given."""
    return {name: value for name, value in values.items() if value is not None}
