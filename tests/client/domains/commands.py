from tests.client.base import ApiBase
from tests.client.models import Command


class CommandsApi(ApiBase):
    def get(self, command_id: str) -> Command:
        return Command.model_validate(self._get(f"/commands/{command_id}"))
