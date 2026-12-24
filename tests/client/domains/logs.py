from tests.client.base import ApiBase
from tests.client.models import CommandLogPage, MissionEventLogPage
from tests.client.response import ApiResponse
from tests.client.routes import LIST_COMMAND_LOG, LIST_MISSION_EVENT_LOG

Query = str | int | None
"""A filter as sent: a test of a bad value passes it as it is (``limit="many"``)."""


class LogsApi(ApiBase):
    """The Logs page's two reads (ADR 0024), admin only: newest first, by keyset cursor."""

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
    ) -> ApiResponse[CommandLogPage]:
        query = _query(
            drone_id=drone_id,
            type=command_type,
            status=status,
            since=since,
            until=until,
            limit=limit,
            cursor=cursor,
        )
        return self._call(LIST_COMMAND_LOG, CommandLogPage, query=query)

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
    ) -> ApiResponse[MissionEventLogPage]:
        query = _query(
            mission_id=mission_id,
            drone_id=drone_id,
            kind=kind,
            since=since,
            until=until,
            limit=limit,
            cursor=cursor,
        )
        return self._call(LIST_MISSION_EVENT_LOG, MissionEventLogPage, query=query)


def _query(**values: Query) -> dict[str, str | int]:
    """The filters that were given."""
    return {name: value for name, value in values.items() if value is not None}
